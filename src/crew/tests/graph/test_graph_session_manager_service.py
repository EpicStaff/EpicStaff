"""GraphSessionManagerService.run_session: statuses, stops and the session's end.

These tests exercise GraphSessionManagerService.run_session() directly,
stubbing out SessionGraphBuilder.compile_from_schema() so we can control
exactly which "custom" chunks stream through the loop -- without building a
real langgraph state machine. This keeps the tests focused on the status and
stop logic that lives in run_session() itself.
"""

from __future__ import annotations

import asyncio
import importlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import pytest_asyncio
import redis
from clients import KnowledgeClient
from dotdict import DotDict
from fakeredis import FakeAsyncRedis
from loguru import logger
from prometheus_client import REGISTRY
from pydantic import ValidationError

from models.graph_models import ErrorMessageData, FinishMessageData, GraphMessage
from services.graph.events import StopEvent
from services.graph.exceptions import StopSession
from services.graph.graph_session_manager_service import GraphSessionManagerService
from services.graph.nodes.knowledge_node import KnowledgeNode
from services.knowledge_search_service import KnowledgeSearchService
from services.redis_service import RedisService
from src.crew.services.graph import session_audit_provider
from src.crew.services.graph.session_audit_provider import emit_session_audit_event
from src.shared.audit.writers.session_writer import SessionAuditWriter
from src.shared.models import (
    KnowledgeNodeData,
    NaiveRagSearchConfig,
    SessionData,
)
from src.shared.models.graph_nodes import GraphData
from src.shared.spend import SpendLimitReached, TokenBudgetReached
from tests.graph.rebuild_counting_dict import RebuildCountingDict
from tests.graph.recording_audit_client import RecordingAuditClient

FLOW_FAILED = "The flow failed."
FLOW_FAILED_ITEM = {"code": "flow_failed", "detail": FLOW_FAILED, "attr": None, "context": None}


def make_finish_chunk(
    session_id: int,
    total_tokens: int,
    execution_order: int = 0,
    name: str = "agent_node",
    subgraph_execution_ids: list[str] | None = None,
) -> tuple[str, GraphMessage]:
    """Build a ("custom", GraphMessage) chunk mimicking an AgentNode/TaskNode
    finish message with token usage attached to output (see agent_node.py
    and custom_message_writer.py add_finish_message)."""
    message_data = FinishMessageData(
        output={
            "message": "ok",
            "token_usage": {
                "total_tokens": total_tokens,
                "prompt_tokens": total_tokens,
                "completion_tokens": 0,
                "successful_requests": 1,
            },
        },
        state={"variables": {}, "state_history": []},
    )
    graph_message = GraphMessage(
        session_id=session_id,
        name=name,
        execution_order=execution_order,
        message_data=message_data,
    )
    if subgraph_execution_ids is not None:
        # Mirrors subgraph_node.py::_execute_subgraph tagging nested
        # messages with the ids of the subgraph(s) they streamed through.
        graph_message.message_data.subgraph_execution_ids = subgraph_execution_ids
    return ("custom", graph_message)


class FakeCompiledGraph:
    """Stands in for the real langgraph CompiledStateGraph returned by
    SessionGraphBuilder.compile_from_schema()."""

    def __init__(self, chunks, final_state=None):
        self._chunks = chunks
        self._final_state = final_state or {
            "variables": DotDict({}),
            "state_history": [],
        }

    async def astream(self, input, config, stream_mode):
        for item in self._chunks:
            yield item
        yield ("values", self._final_state)


@pytest.fixture(autouse=True)
def _reset_singleton():
    """GraphSessionManagerService is a process-wide singleton
    (utils/singleton_meta.py). Reset it around every test so instantiating
    it with test-only mocks doesn't leak into/from other test modules."""
    from utils.singleton_meta import SingletonMeta

    SingletonMeta._instances.pop(GraphSessionManagerService, None)
    yield
    SingletonMeta._instances.pop(GraphSessionManagerService, None)


@pytest.fixture
def service():
    redis_service = Mock()
    redis_service.aupdate_session_status = AsyncMock()
    redis_service.aset_session_final_variables = AsyncMock()
    redis_service.aadd_graph_message = AsyncMock()

    svc = GraphSessionManagerService(
        redis_service=redis_service,
        python_code_executor_service=Mock(),
        session_schema_channel="session_schema",
        session_timeout_channel="session_timeout",
        stop_session_channel="stop_session",
        knowledge_search_service=Mock(),
        secrets_cryptographer=Mock(),
    )
    return svc


def _session_data(
    session_id: int,
    token_budget: int | None = None,
    initial_state: dict | None = None,
    audit_retention_days: int = 0,
) -> SessionData:
    return SessionData(
        id=session_id,
        org_id=1,
        graph=GraphData(name="g", entrypoint="__end__", end_node=None),
        initial_state=initial_state or {},
        token_budget=token_budget,
        audit_retention_days=audit_retention_days,
    )


class FakeRememberedOutputsStore:
    async def clear(self, session_id):
        return None


def _patch_builder(
    monkeypatch, compiled_graph, end_node_result=None, remembered_outputs_store=None
):
    class FakeSessionGraphBuilder:
        def __init__(self, *args, **kwargs):
            self.end_node_result = end_node_result or {}
            self.remembered_outputs_store = (
                remembered_outputs_store or FakeRememberedOutputsStore()
            )

        def compile_from_schema(self, session_data):
            return compiled_graph

    monkeypatch.setattr(
        "services.graph.graph_session_manager_service.SessionGraphBuilder",
        FakeSessionGraphBuilder,
    )


@pytest.mark.asyncio
async def test_session_graph_builder_receives_the_subflow_dispatch_client(service, monkeypatch):
    built = []
    compiled_graph = FakeCompiledGraph([make_finish_chunk(1, total_tokens=1)])

    class RecordingSessionGraphBuilder:
        end_node_result: dict = {}
        remembered_outputs_store = FakeRememberedOutputsStore()

        def __init__(self, **kwargs):
            built.append(kwargs)

        def compile_from_schema(self, session_data):
            return compiled_graph

    monkeypatch.setattr(
        "services.graph.graph_session_manager_service.SessionGraphBuilder",
        RecordingSessionGraphBuilder,
    )
    dispatch_client = object()
    service.subflow_dispatch_client = dispatch_client

    await service.run_session(_session_data(1), StopEvent())

    assert [kwargs["subflow_dispatch_client"] for kwargs in built] == [dispatch_client]


def _classification_check_refusing(refusal: Exception):
    # json_llm's check raises inside the classification node, before its LLM call.
    def build(session_id: int, stop_event: StopEvent):
        async def run(state, writer):
            raise refusal

        return run

    return build


SPEND_LIMIT_REFUSAL = {
    "type": "client_error",
    "errors": [
        {
            "code": "spend_limit_reached",
            "detail": "This organization reached its monthly spend limit ($500.00).",
            "attr": None,
            "context": {
                "period": "month",
                "limit_usd": "500.00",
                "spent_usd": "500.210000",
                "resets_at": "2027-01-01T00:00:00Z",
            },
        }
    ],
}


def _knowledge_node_refused_by_knowledge(continue_on_search_error: bool):
    # knowledge_new answers the search with the 429 of a reached spend limit.
    def build(session_id: int, stop_event: StopEvent):
        knowledge_client = KnowledgeClient(
            base_url="http://knowledge.test/",
            transport=httpx.MockTransport(lambda request: httpx.Response(429, json=SPEND_LIMIT_REFUSAL)),
        )
        node = KnowledgeNode(
            session_id=session_id,
            node_name="knowledge_node",
            stop_event=stop_event,
            input_map={},
            output_variable_path=None,
            collection_id=5,
            rag_type_id="naive:2",
            query="what is indexed",
            rag_search_config=NaiveRagSearchConfig(),
            knowledge_search_service=KnowledgeSearchService(
                redis_service=Mock(), knowledge_client=knowledge_client
            ),
            continue_on_search_error=continue_on_search_error,
        )
        return lambda state, writer: node.run(state, writer=writer)

    return build


class _NodesThenLaterNode(FakeCompiledGraph):
    """Runs ``first_node`` on the session state, then records that a later node ran."""

    def __init__(self, first_node, later_node_runs: list):
        super().__init__([])
        self._first_node = first_node
        self._later_node_runs = later_node_runs

    async def astream(self, input, config, stream_mode):
        # Like langgraph, what the node wrote streams out before its exception ends the run.
        written = []
        try:
            await self._first_node(input, written.append)
        except Exception as error:
            for message in written:
                yield ("custom", message)
            raise error
        for message in written:
            yield ("custom", message)
        self._later_node_runs.append("later_node")
        yield ("values", self._final_state)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first_node", "stop_reason"),
    [
        pytest.param(
            _classification_check_refusing(TokenBudgetReached(1000, 1000)),
            "token budget exceeded",
            id="budget-classification-check-raises",
        ),
        pytest.param(
            _classification_check_refusing(
                SpendLimitReached(
                    "month", Decimal("500.00"), Decimal("500.210000"), datetime(2027, 1, 1, tzinfo=UTC)
                )
            ),
            "spend limit reached",
            id="spend-limit-classification-check-raises",
        ),
        pytest.param(
            _knowledge_node_refused_by_knowledge(continue_on_search_error=False),
            "spend limit reached",
            id="spend-limit-knowledge-search-429",
        ),
        pytest.param(
            # Skipping a busy knowledge service must not skip a reached spend limit.
            _knowledge_node_refused_by_knowledge(continue_on_search_error=True),
            "spend limit reached",
            id="spend-limit-knowledge-search-429-continue-on-search-error",
        ),
    ],
)
async def test_refusal_from_a_node_ends_the_session_stopped_before_the_next_node(
    service, monkeypatch, first_node, stop_reason
):
    session_id = 1
    stop_event = StopEvent()
    later_node_runs = []
    _patch_builder(
        monkeypatch, _NodesThenLaterNode(first_node(session_id, stop_event), later_node_runs)
    )

    await service.run_session(_session_data(session_id, token_budget=1000), stop_event)

    status_calls = service.redis_service.aupdate_session_status.call_args_list
    assert [call.kwargs["status"] for call in status_calls] == ["run", "stop"]
    assert status_calls[-1].kwargs["reason"] == stop_reason
    assert later_node_runs == []
    service.redis_service.aset_session_final_variables.assert_not_called()
    # A refusal is a stop, not a node failure: no error card reaches the client.
    streamed_types = [
        json.loads(call.args[1])["message_data"]["message_type"]
        for call in service.redis_service.aadd_graph_message.call_args_list
    ]
    assert "error" not in streamed_types


@pytest.mark.asyncio
async def test_knowledge_search_refused_for_the_spend_limit_names_the_sessions_organisation_and_stops_it(
    service,
):
    # The real graph builder runs, so how the organisation reaches the search is left to the code.
    search_requests: list[dict] = []

    def knowledge_service(request: httpx.Request) -> httpx.Response:
        search_requests.append(json.loads(request.content))
        return httpx.Response(429, json=SPEND_LIMIT_REFUSAL)

    service.knowledge_search_service = KnowledgeSearchService(
        redis_service=Mock(),
        knowledge_client=KnowledgeClient(
            base_url="http://knowledge.test/", transport=httpx.MockTransport(knowledge_service)
        ),
    )
    session_data = SessionData(
        id=9,
        org_id=4,
        graph=GraphData(
            name="g",
            entrypoint="knowledge_node",
            end_node=None,
            knowledge_node_list=[
                KnowledgeNodeData(
                    node_name="knowledge_node",
                    collection_id=5,
                    rag_type_id="naive:2",
                    query="what is indexed",
                    rag_search_config=NaiveRagSearchConfig(),
                    input_map={},
                )
            ],
        ),
        initial_state={},
        audit_retention_days=0,
    )

    await service.run_session(session_data, StopEvent())

    assert [(body["org_id"], body["session_id"]) for body in search_requests] == [(4, 9)]
    status_calls = service.redis_service.aupdate_session_status.call_args_list
    assert [call.kwargs["status"] for call in status_calls] == ["run", "stop"]
    assert status_calls[-1].kwargs["reason"] == "spend limit reached"


@pytest.mark.parametrize("token_budget", [0, -5])
def test_session_data_with_a_non_positive_token_budget_is_rejected(token_budget):
    # A zero budget would stop every run at its first token.
    payload = _session_data(1).model_dump() | {"token_budget": token_budget}

    with pytest.raises(ValidationError):
        SessionData.model_validate_json(json.dumps(payload))


@pytest.mark.asyncio
async def test_token_budget_in_flow_variables_is_an_ordinary_variable(service, monkeypatch):
    # A flow variable named like the old reserved transport key is not a budget:
    # it must neither stop the run nor be removed.
    session_id = 2
    stream_inputs = []

    class InputCapturingGraph(FakeCompiledGraph):
        async def astream(self, input, config, stream_mode):
            stream_inputs.append(input)
            async for item in super().astream(input, config, stream_mode):
                yield item

    _patch_builder(
        monkeypatch,
        InputCapturingGraph([make_finish_chunk(session_id, total_tokens=10_000)]),
    )
    stop_event = StopEvent()

    await service.run_session(
        _session_data(session_id, initial_state={"__token_budget__": 0}), stop_event
    )

    statuses = [
        call.kwargs["status"]
        for call in service.redis_service.aupdate_session_status.call_args_list
    ]
    assert statuses == ["run", "end"]
    assert not stop_event.is_set()
    assert stream_inputs[0]["variables"] == {"__token_budget__": 0}


@pytest.mark.asyncio
async def test_handle_stop_session_skips_status_publish_when_not_in_pool(service):
    session_id = 999
    data = json.dumps({"session_id": session_id})

    await service._handle_stop_session(data)

    service.redis_service.aupdate_session_status.assert_not_called()
    assert session_id not in service.session_graph_pool


@pytest.mark.asyncio
async def test_timeout_of_a_session_crew_does_not_hold_publishes_expired(service):
    # A session crew lost (its process restarted) is cleaned up this way. A session waiting
    # for approval gets this too; Django's status listener ignores it for that one.
    session_id = 997

    await service._handle_session_timeout(json.dumps({"session_id": session_id, "action": "timeout"}))

    service.redis_service.aupdate_session_status.assert_awaited_once_with(
        session_id=session_id, status="expired"
    )


@pytest.mark.asyncio
async def test_handle_stop_session_publishes_status_when_in_pool(service):
    session_id = 998
    running_session = SimpleNamespace(stop_event=StopEvent())
    service.session_graph_pool[session_id] = running_session

    data = json.dumps({"session_id": session_id})
    await service._handle_stop_session(data)

    service.redis_service.aupdate_session_status.assert_called_once_with(
        session_id=session_id, status="stop"
    )
    assert running_session.stop_event.is_set()
    assert session_id not in service.session_graph_pool


@pytest.mark.asyncio
async def test_streamed_messages_and_graph_end_go_to_the_stream_before_end_status(
    service, monkeypatch
):
    session_id = 31
    _patch_builder(
        monkeypatch, FakeCompiledGraph([make_finish_chunk(session_id, total_tokens=5)])
    )

    await service.run_session(_session_data(session_id), StopEvent())

    calls = [
        (name, call_args, call_kwargs)
        for name, call_args, call_kwargs in service.redis_service.mock_calls
        if name in ("aadd_graph_message", "aupdate_session_status")
    ]
    added_messages = [
        json.loads(call_args[1]) for name, call_args, _ in calls if name == "aadd_graph_message"
    ]
    assert [message["message_data"]["message_type"] for message in added_messages] == [
        "finish",
        "graph_end",
    ]
    assert all(message["session_id"] == session_id for message in added_messages)
    assert len({message["uuid"] for message in added_messages}) == 2
    assert [name for name, _, call_kwargs in calls if call_kwargs.get("status") != "run"] == [
        "aadd_graph_message",
        "aadd_graph_message",
        "aupdate_session_status",
    ]


def _redis_calls(service, *names):
    return [
        (name, call_kwargs)
        for name, _, call_kwargs in service.redis_service.mock_calls
        if name in names
    ]


@pytest.mark.asyncio
async def test_end_writes_final_variables_before_publishing_end_status(
    service, monkeypatch
):
    session_id = 40
    final_state = {
        "variables": DotDict({"final_result": "done", "counter": 3}),
        "state_history": [],
    }
    _patch_builder(monkeypatch, FakeCompiledGraph([], final_state=final_state))

    await service.run_session(_session_data(session_id), StopEvent())

    assert _redis_calls(
        service, "aupdate_session_status", "aset_session_final_variables"
    ) == [
        ("aupdate_session_status", {"session_id": session_id, "status": "run"}),
        (
            "aset_session_final_variables",
            {
                "session_id": session_id,
                "variables": {"final_result": "done", "counter": 3},
            },
        ),
        ("aupdate_session_status", {"session_id": session_id, "status": "end"}),
    ]


@pytest.mark.asyncio
async def test_end_is_published_when_final_variables_write_fails(service, monkeypatch):
    session_id = 41
    _patch_builder(monkeypatch, FakeCompiledGraph([]))
    service.redis_service.aset_session_final_variables.side_effect = (
        redis.ConnectionError("redis down")
    )

    await service.run_session(_session_data(session_id), StopEvent())

    statuses = [
        call.kwargs["status"]
        for call in service.redis_service.aupdate_session_status.call_args_list
    ]
    assert statuses == ["run", "end"]


@pytest.mark.asyncio
async def test_unserialisable_final_variables_end_the_session_as_error(
    service, monkeypatch
):
    session_id = 44
    final_state = {
        "variables": DotDict({"finished_at": datetime(2026, 1, 1)}),
        "state_history": [],
    }
    _patch_builder(monkeypatch, FakeCompiledGraph([], final_state=final_state))

    # The real write, onto fake Redis (RedisService is a singleton, so bind it by hand).
    service.redis_service.aset_session_final_variables.side_effect = partial(
        RedisService.aset_session_final_variables,
        SimpleNamespace(aioredis_client=FakeAsyncRedis()),
    )

    await service.run_session(_session_data(session_id), StopEvent())

    status_calls = service.redis_service.aupdate_session_status.call_args_list
    assert [call.kwargs["status"] for call in status_calls] == ["run", "error"]
    # The TypeError's text names the unserialisable value; only the public
    # message reaches Redis.
    assert status_calls[-1].kwargs["error"] == FLOW_FAILED_ITEM


@pytest.mark.asyncio
async def test_failed_session_does_not_write_final_variables(service, monkeypatch):
    session_id = 43

    class FailingGraph:
        async def astream(self, input, config, stream_mode):
            raise RuntimeError("node crashed")
            yield

    _patch_builder(monkeypatch, FailingGraph())

    await service.run_session(_session_data(session_id), StopEvent())

    service.redis_service.aset_session_final_variables.assert_not_called()
    statuses = [
        call.kwargs["status"]
        for call in service.redis_service.aupdate_session_status.call_args_list
    ]
    assert statuses == ["run", "error"]


@pytest.mark.asyncio
async def test_failed_session_reports_the_flow_failed_fact_to_redis_and_audit(
    service, monkeypatch, captured_logs
):
    """A crashing session must not put raw exception text into either sink.

    The Redis session status is what the frontend polls, and the audit
    session-end row is what the organization's trail keeps forever; both get
    the fixed fact, and the raw error goes only to the log.
    """
    audit_calls: list[tuple[str, dict]] = []

    class RecordingAuditWriter:
        async def add_session_start(self, **kwargs):
            audit_calls.append(("start", kwargs))

        async def add_session_end(self, **kwargs):
            audit_calls.append(("end", kwargs))

    secret = "postgresql://flow:s3cret@db-internal:5432"

    class FailingGraph:
        async def astream(self, input, config, stream_mode):
            raise RuntimeError(f"could not connect to {secret}")
            yield

    monkeypatch.setattr(
        "services.graph.graph_session_manager_service.get_session_audit_writer",
        RecordingAuditWriter,
    )
    _patch_builder(monkeypatch, FailingGraph())

    await service.run_session(_session_data(47), StopEvent())
    async with asyncio.timeout(1):
        while len(audit_calls) < 2:
            await asyncio.sleep(0)

    status_call = service.redis_service.aupdate_session_status.call_args_list[-1]
    assert status_call.kwargs["status"] == "error"
    assert status_call.kwargs["error"] == FLOW_FAILED_ITEM

    end_call = audit_calls[-1][1]
    assert end_call["name"] == "Session Failed"
    assert end_call["details"] == {"error": FLOW_FAILED}
    assert any(secret in line for line in captured_logs)


def _error_chunk(session_id: int, detail: str) -> tuple[str, GraphMessage]:
    """The error card a failing node streams before its exception ends the run."""
    return (
        "custom",
        GraphMessage(
            session_id=session_id,
            name="Save lead #3",
            execution_order=1,
            message_data=ErrorMessageData(
                error={"code": "key_value_failed", "detail": detail, "attr": None, "context": None}
            ),
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("streamed", "expected_status_data", "expected_audit_error"),
    [
        pytest.param(
            ["error"],
            {},
            'Key-Value node "Save lead #3" couldn\'t read its table.',
            id="node-failed-after-its-error-card",
        ),
        # A parallel branch finished in the same step, after the failing node's card.
        pytest.param(
            ["error", "finish"],
            {},
            'Key-Value node "Save lead #3" couldn\'t read its table.',
            id="node-failed-while-a-parallel-node-finished",
        ),
        # The node's step ended normally (its error went down an error route), so a
        # later failure is not the node's.
        pytest.param(
            ["error", "values", "finish"],
            {"error": FLOW_FAILED_ITEM},
            FLOW_FAILED,
            id="failure-after-a-handled-node-error",
        ),
    ],
)
async def test_failed_session_after_a_node_error_card_shows_one_error_text(
    service, monkeypatch, streamed, expected_status_data, expected_audit_error
):
    session_id = 48
    node_error = 'Key-Value node "Save lead #3" couldn\'t read its table.'
    chunk_by_kind = {
        "error": _error_chunk(session_id, node_error),
        "values": ("values", {"variables": DotDict({}), "state_history": []}),
        "finish": make_finish_chunk(session_id, total_tokens=0),
    }
    chunks = [chunk_by_kind[kind] for kind in streamed]
    audit_calls: list[dict] = []

    class RecordingAuditWriter:
        async def add_session_start(self, **kwargs):
            audit_calls.append(kwargs)

        async def add_session_end(self, **kwargs):
            audit_calls.append(kwargs)

    class GraphFailingAfterChunks:
        async def astream(self, input, config, stream_mode):
            for chunk in chunks:
                yield chunk
            raise RuntimeError("the node's raw error")

    monkeypatch.setattr(
        "services.graph.graph_session_manager_service.get_session_audit_writer",
        RecordingAuditWriter,
    )
    _patch_builder(monkeypatch, GraphFailingAfterChunks())

    await service.run_session(_session_data(session_id), StopEvent())
    async with asyncio.timeout(1):
        while len(audit_calls) < 2:
            await asyncio.sleep(0)

    status_call = service.redis_service.aupdate_session_status.call_args_list[-1]
    assert status_call.kwargs["status"] == "error"
    assert {
        key: value for key, value in status_call.kwargs.items() if key not in ("session_id", "status")
    } == expected_status_data
    assert audit_calls[-1]["details"] == {"error": expected_audit_error}


class _ReprCountingStr(str):
    """A state value that counts how often it is rendered into a log line."""

    render_count = 0

    def __repr__(self):
        type(self).render_count += 1
        return super().__repr__()


@pytest.fixture
def production_log_level():
    """Configure the crew stdout sink at INFO, the production level, for one test.

    The suite may run with any CREW_LOG_LEVEL (CI uses the dev default, DEBUG), so the
    level is pinned here and the suite's own sink is restored afterwards.
    """
    import settings
    import utils.logger

    suite_log_level = settings.LOG_LEVEL
    settings.LOG_LEVEL = "INFO"
    importlib.reload(utils.logger)
    yield
    settings.LOG_LEVEL = suite_log_level
    importlib.reload(utils.logger)


@pytest.mark.asyncio
async def test_streamed_state_is_not_rendered_for_debug_logs_at_info_level(
    service, monkeypatch, production_log_level
):
    _ReprCountingStr.render_count = 0
    final_state = {
        "variables": DotDict({}),
        "state_history": [_ReprCountingStr("large node output")],
    }
    _patch_builder(monkeypatch, FakeCompiledGraph([], final_state=final_state))

    await service.run_session(_session_data(45), StopEvent())

    statuses = [
        call.kwargs["status"]
        for call in service.redis_service.aupdate_session_status.call_args_list
    ]
    assert statuses == ["run", "end"]
    assert _ReprCountingStr.render_count == 0


@pytest.mark.asyncio
async def test_audit_writer_failure_does_not_fail_the_session(service, monkeypatch):
    def broken_audit_writer():
        raise RuntimeError("audit client misconfigured")

    monkeypatch.setattr(
        "services.graph.graph_session_manager_service.get_session_audit_writer",
        broken_audit_writer,
    )
    _patch_builder(monkeypatch, FakeCompiledGraph([]))

    await service.run_session(_session_data(46), StopEvent())

    statuses = [
        call.kwargs.get("status")
        for call in service.redis_service.aupdate_session_status.call_args_list
    ]
    assert "end" in statuses
    assert "error" not in statuses



@pytest.mark.asyncio
async def test_streamed_message_state_is_sent_without_being_rebuilt(service, monkeypatch):
    session_id = 32
    variables = RebuildCountingDict(customer=RebuildCountingDict(name="Ada"))
    finish_chunk = (
        "custom",
        GraphMessage(
            session_id=session_id,
            name="python_node",
            execution_order=0,
            message_data=FinishMessageData(output={}, state={"variables": variables}),
        ),
    )
    _patch_builder(monkeypatch, FakeCompiledGraph([finish_chunk]))
    RebuildCountingDict.constructions = 0

    await service.run_session(_session_data(session_id), StopEvent())

    assert RebuildCountingDict.constructions == 0
    first_added = service.redis_service.aadd_graph_message.await_args_list[0]
    assert json.loads(first_added.args[1])["message_data"]["state"]["variables"] == {
        "customer": {"name": "Ada"}
    }


@pytest.mark.asyncio
async def test_session_stopped_while_queued_does_not_run(service, monkeypatch):
    _patch_builder(monkeypatch, FakeCompiledGraph([]))

    stop_event = StopEvent(default_status="expired")
    stop_event.set()

    await service.session_runner(_session_data(session_id=3), stop_event)

    service.redis_service.aupdate_session_status.assert_not_called()


@pytest.mark.asyncio
async def test_session_stopped_while_queued_is_audited_as_skipped(service, monkeypatch):
    audit_calls: list[tuple[str, dict]] = []

    class RecordingAuditWriter:
        async def add_session_start(self, **kwargs):
            audit_calls.append(("start", kwargs))

        async def add_session_end(self, **kwargs):
            audit_calls.append(("end", kwargs))

    monkeypatch.setattr(
        "services.graph.graph_session_manager_service.get_session_audit_writer",
        RecordingAuditWriter,
    )
    _patch_builder(monkeypatch, FakeCompiledGraph([]))
    stop_event = StopEvent(default_status="expired")
    stop_event.set()

    await service.session_runner(_session_data(session_id=4), stop_event)
    async with asyncio.timeout(1):
        while len(audit_calls) < 2:
            await asyncio.sleep(0)

    assert [kind for kind, _ in audit_calls] == ["start", "end"]
    end_call = audit_calls[1][1]
    assert end_call["session_id"] == 4
    assert end_call["name"] == "Session Skipped"
    assert end_call["details"] == {
        "reason": "stopped while queued",
        "session_status": "expired",
    }


@pytest.fixture
def audit_client(monkeypatch):
    client = RecordingAuditClient()
    writer = SessionAuditWriter(client)
    monkeypatch.setattr(session_audit_provider, "SESSION_AUDIT_TRAIL_ENABLED", True)
    monkeypatch.setattr(session_audit_provider, "get_session_audit_writer", lambda: writer)
    monkeypatch.setattr(
        "services.graph.graph_session_manager_service.get_session_audit_writer", lambda: writer
    )
    return client


@pytest.fixture
def captured_logs():
    lines: list[str] = []
    sink_id = logger.add(lines.append, level="WARNING")
    yield lines
    logger.remove(sink_id)


async def _wait_for_audit_events(client, count: int) -> None:
    async with asyncio.timeout(1):
        while len(client.events) < count:
            await asyncio.sleep(0)


class RaisingCompiledGraph:
    def __init__(self, error: BaseException):
        self._error = error

    async def astream(self, input, config, stream_mode):
        raise self._error
        yield


AUDITED_SESSION_ID = 61

# Every way a session can end. The event count is the session start (identity
# document + event), any node events, and the session end.
TERMINAL_PATHS = [
    pytest.param(
        lambda: FakeCompiledGraph([make_finish_chunk(AUDITED_SESSION_ID, 10)]),
        False,
        "Session End",
        4,
        id="completed",
    ),
    pytest.param(
        lambda: RaisingCompiledGraph(RuntimeError("node crashed")),
        False,
        "Session Failed",
        3,
        id="failed",
    ),
    pytest.param(
        lambda: RaisingCompiledGraph(asyncio.CancelledError()),
        False,
        "Session Cancelled",
        3,
        id="cancelled",
    ),
    pytest.param(
        lambda: RaisingCompiledGraph(StopSession(status="stop")),
        False,
        "Session Stopped",
        3,
        id="stopped",
    ),
    pytest.param(
        lambda: FakeCompiledGraph([]),
        True,
        "Session Skipped",
        3,
        id="skipped-in-queue",
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("build_graph", "stopped_while_queued", "end_event_name", "event_count"), TERMINAL_PATHS
)
async def test_every_audit_event_carries_the_sessions_retention_and_none_follow_the_end(
    service,
    monkeypatch,
    audit_client,
    captured_logs,
    build_graph,
    stopped_while_queued,
    end_event_name,
    event_count,
):
    _patch_builder(monkeypatch, build_graph())
    stop_event = StopEvent()
    if stopped_while_queued:
        stop_event.set()

    await service.session_runner(
        _session_data(AUDITED_SESSION_ID, audit_retention_days=90), stop_event
    )
    await _wait_for_audit_events(audit_client, event_count)

    assert audit_client.events[-1].name == end_event_name
    assert [event.retention_days for event in audit_client.events] == [90] * event_count

    logs_before_late_message = len(captured_logs)
    _, late_message = make_finish_chunk(AUDITED_SESSION_ID, 1)
    emit_session_audit_event(GraphMessage.encode_payload(late_message.to_payload()))
    await asyncio.sleep(0)

    assert len(audit_client.events) == event_count
    assert any(
        f"No audit context for session {AUDITED_SESSION_ID}" in line
        for line in captured_logs[logs_before_late_message:]
    )


ESCAPING_SESSION_ID = 63


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("graph_error", "failing_status"),
    [
        pytest.param(StopSession(status="stop"), "stop", id="stopped"),
        pytest.param(RuntimeError("node crashed"), "error", id="failed"),
    ],
)
async def test_audit_context_is_cleared_when_an_error_escapes_the_session(
    service, monkeypatch, audit_client, captured_logs, graph_error, failing_status
):
    _patch_builder(monkeypatch, RaisingCompiledGraph(graph_error))

    async def update_status(session_id, status, **kwargs):
        if status == failing_status:
            raise redis.ConnectionError("redis down")

    service.redis_service.aupdate_session_status.side_effect = update_status

    with pytest.raises(redis.ConnectionError):
        await service.session_runner(_session_data(ESCAPING_SESSION_ID), StopEvent())
    await _wait_for_audit_events(audit_client, 2)
    events_after_session = len(audit_client.events)

    logs_before_late_message = len(captured_logs)
    _, late_message = make_finish_chunk(ESCAPING_SESSION_ID, 1)
    emit_session_audit_event(GraphMessage.encode_payload(late_message.to_payload()))
    await asyncio.sleep(0)

    assert len(audit_client.events) == events_after_session
    assert any(
        f"No audit context for session {ESCAPING_SESSION_ID}" in line
        for line in captured_logs[logs_before_late_message:]
    )


class FailingRememberedOutputsStore:
    async def clear(self, session_id):
        raise redis.ConnectionError("redis down")


@pytest.mark.asyncio
async def test_cleanup_failure_after_a_completed_run_audits_the_session_as_failed_last(
    service, monkeypatch, audit_client
):
    _patch_builder(
        monkeypatch,
        FakeCompiledGraph([]),
        remembered_outputs_store=FailingRememberedOutputsStore(),
    )

    await service.session_runner(_session_data(64, audit_retention_days=90), StopEvent())
    # Session start (identity + event), then both end events.
    await _wait_for_audit_events(audit_client, 4)

    assert [event.name for event in audit_client.events[-2:]] == [
        "Session End",
        "Session Failed",
    ]
    assert [event.status for event in audit_client.events[-2:]] == ["completed", "failed"]
    assert [event.retention_days for event in audit_client.events] == [90] * 4
    statuses = [
        call.kwargs["status"]
        for call in service.redis_service.aupdate_session_status.call_args_list
    ]
    assert statuses == ["run", "end", "error"]


# --- Intake: one run per session id, a resume acknowledged when it is queued -----------------

RESUME = {
    "checkpoint": "Y2hlY2twb2ludA==",
    "checkpoint_format": "langgraph-jsonplus/1",
    "envelope": {"remembered_outputs": []},
    "decision": {
        "decision": "approved",
        "answer": True,
        "comment": None,
        "decided_by": {"kind": "member", "user_id": 5},
        "decided_by_display": "Mia Member",
        "decided_at": "2026-12-11T09:00:00+00:00",
    },
}


class OneSlotCrew:
    """A crew with one session slot whose runs block until `release()`.

    Sessions arrive as the messages Django publishes on the session schema channel.
    """

    def __init__(self, monkeypatch):
        self.runs: list[int] = []
        self._released = asyncio.Event()
        redis_service = Mock()
        redis_service.aupdate_session_status = AsyncMock()
        redis_service.aset_session_final_variables = AsyncMock()
        redis_service.aadd_graph_message = AsyncMock()
        redis_service.asubscribe = AsyncMock()
        self.service = GraphSessionManagerService(
            redis_service=redis_service,
            python_code_executor_service=Mock(),
            session_schema_channel="session_schema",
            session_timeout_channel="session_timeout",
            stop_session_channel="stop_session",
            knowledge_search_service=Mock(),
            secrets_cryptographer=Mock(),
            max_concurrent_sessions=1,
        )
        crew = self

        class BlockingGraph:
            def __init__(self, session_data):
                self._session_id = session_data.id
                # A resumable checkpoint has its interrupt pending until the run continues.
                self._interrupt_pending = session_data.resume is not None

            async def astream(self, input, config, stream_mode, **options):
                self._interrupt_pending = False
                crew.runs.append(self._session_id)
                await crew._released.wait()
                yield ("values", {"variables": DotDict({}), "state_history": []})

            async def aget_state(self, config):
                return SimpleNamespace(
                    interrupts=(SimpleNamespace(id="interrupt-1"),) if self._interrupt_pending else ()
                )

        class RememberedOutputs(FakeRememberedOutputsStore):
            async def restore_entries(self, session_id, entries):
                return None

        class Builder:
            def __init__(self, *args, **kwargs):
                self.end_node_result = {}
                self.remembered_outputs_store = RememberedOutputs()

            def compile_from_schema(self, session_data):
                return BlockingGraph(session_data)

        monkeypatch.setattr(
            "services.graph.graph_session_manager_service.SessionGraphBuilder", Builder
        )
        # A resumed session would load its checkpoint first; these tests are about intake.
        monkeypatch.setattr(
            "services.graph.graph_session_manager_service.load_checkpoint",
            lambda *args: None,
        )

    async def receive(self, session_id: int, resume: dict | None = None) -> None:
        session = SessionData.model_validate(
            {**_session_data(session_id).model_dump(mode="json"), "resume": resume}
        )
        await self.service._listen_callback(
            {"channel": "session_schema", "data": session.model_dump_json()}
        )

    def statuses_of(self, session_id: int) -> list[str]:
        return [
            call.kwargs["status"]
            for call in self.service.redis_service.aupdate_session_status.await_args_list
            if call.kwargs["session_id"] == session_id
        ]

    async def settle(self) -> None:
        for _ in range(20):
            await asyncio.sleep(0)

    async def wait_until(self, condition) -> None:
        async with asyncio.timeout(2):
            while not condition():
                await asyncio.sleep(0)

    def release(self) -> None:
        self._released.set()

    async def finish(self) -> None:
        """Release every run and wait until crew holds no session."""
        self.release()
        await self.wait_until(lambda: not self.service.session_graph_pool)
        await self.settle()


@pytest_asyncio.fixture
async def one_slot_crew(monkeypatch):
    crew = OneSlotCrew(monkeypatch)
    crew.service.start()
    yield crew
    crew.service._worker_task.cancel()
    crew.service._listener_task.cancel()


@pytest.mark.asyncio
async def test_a_resume_is_acknowledged_as_run_while_it_waits_for_a_slot(one_slot_crew):
    await one_slot_crew.receive(1)
    await one_slot_crew.wait_until(lambda: one_slot_crew.runs == [1])

    await one_slot_crew.receive(2, resume=RESUME)
    await one_slot_crew.settle()

    # Session 1 still holds the only slot; session 2 is queued, and Django must stop
    # counting it as a lost resume.
    assert one_slot_crew.runs == [1]
    assert one_slot_crew.statuses_of(2) == ["run"]
    await one_slot_crew.finish()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("again", "resume"),
    [
        pytest.param(1, None, id="start-again-of-the-running-session"),
        pytest.param(2, None, id="start-again-of-a-queued-session"),
        pytest.param(2, RESUME, id="resume-again-of-a-queued-session"),
    ],
)
async def test_a_session_crew_already_holds_is_not_run_twice(one_slot_crew, again, resume):
    await one_slot_crew.receive(1)
    await one_slot_crew.wait_until(lambda: one_slot_crew.runs == [1])
    await one_slot_crew.receive(2, resume=resume)
    await one_slot_crew.settle()

    await one_slot_crew.receive(again, resume=resume if again == 2 else None)
    await one_slot_crew.finish()

    assert sorted(one_slot_crew.runs) == [1, 2]


@pytest.mark.asyncio
async def test_a_resume_whose_interrupt_is_not_in_the_flow_ends_as_error_without_running(
    service, monkeypatch
):
    # The flow changed under the paused session: the graph built from it has no pending interrupt.
    restored: list[int] = []
    streamed: list[int] = []

    class RememberedOutputs(FakeRememberedOutputsStore):
        async def restore_entries(self, session_id, entries):
            restored.append(session_id)

    class GraphWithoutTheInterruptedNode:
        async def astream(self, input, config, stream_mode, **options):
            streamed.append(1)
            yield ("values", {"variables": DotDict({}), "state_history": []})

        async def aget_state(self, config):
            return SimpleNamespace(interrupts=())

    _patch_builder(
        monkeypatch, GraphWithoutTheInterruptedNode(), remembered_outputs_store=RememberedOutputs()
    )
    monkeypatch.setattr(
        "services.graph.graph_session_manager_service.load_checkpoint", lambda *args: None
    )
    resumed = SessionData.model_validate(
        {**_session_data(65).model_dump(mode="json"), "resume": RESUME}
    )

    await service.session_runner(resumed, StopEvent())

    statuses = service.redis_service.aupdate_session_status.await_args_list
    assert [call.kwargs["status"] for call in statuses] == ["error"]
    assert "The paused session can no longer be resumed." in json.dumps(statuses[0].kwargs)
    assert restored == []
    assert streamed == []


def _session_metric(name: str, labels: dict[str, str] | None = None) -> float:
    return REGISTRY.get_sample_value(name, labels or {}) or 0


class HeldGraph(FakeCompiledGraph):
    """A graph whose run waits, after it has started, until `release` is set."""

    def __init__(self):
        super().__init__([])
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def astream(self, input, config, stream_mode):
        self.started.set()
        await self.release.wait()
        yield ("values", self._final_state)


@pytest.mark.asyncio
async def test_session_metrics_count_a_run_only_while_it_runs(service, monkeypatch):
    graph = HeldGraph()
    _patch_builder(monkeypatch, graph)
    in_progress_before = _session_metric("epicstaff_sessions_in_progress")

    run = asyncio.create_task(service.run_session(_session_data(901), StopEvent()))
    await graph.started.wait()
    in_progress_while_running = _session_metric("epicstaff_sessions_in_progress")
    graph.release.set()
    await run

    assert in_progress_while_running == in_progress_before + 1
    assert _session_metric("epicstaff_sessions_in_progress") == in_progress_before


def _expired_stop_event() -> StopEvent:
    stop_event = StopEvent()
    stop_event.status = "expired"
    stop_event.set()
    return stop_event


def _set_stop_event() -> StopEvent:
    stop_event = StopEvent()
    stop_event.set()
    return stop_event


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("graph", "make_stop_event", "status"),
    [
        (FakeCompiledGraph([]), StopEvent, "end"),
        (RaisingCompiledGraph(RuntimeError("node crashed")), StopEvent, "error"),
        (FakeCompiledGraph([]), _set_stop_event, "stop"),
        (FakeCompiledGraph([]), _expired_stop_event, "expired"),
    ],
)
async def test_session_metrics_count_a_finished_run_once_under_its_final_status(
    service, monkeypatch, graph, make_stop_event, status
):
    _patch_builder(monkeypatch, graph)
    finished_before = {
        known: _session_metric("epicstaff_sessions_finished_total", {"status": known})
        for known in ("end", "error", "stop", "expired")
    }
    timed_before = _session_metric("epicstaff_session_duration_seconds_count")
    in_progress_before = _session_metric("epicstaff_sessions_in_progress")

    await service.run_session(_session_data(902), make_stop_event())

    finished = {
        known: _session_metric("epicstaff_sessions_finished_total", {"status": known})
        - finished_before[known]
        for known in finished_before
    }
    assert finished == {known: 1 if known == status else 0 for known in finished_before}
    assert _session_metric("epicstaff_session_duration_seconds_count") == timed_before + 1
    assert _session_metric("epicstaff_sessions_in_progress") == in_progress_before
