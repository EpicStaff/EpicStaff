"""AgentTaskService: crew's adapter to the agent microservice over Redis Streams.

A run publishes `agent.run` on the request stream with the request blob under a
Redis key, then reads only its own result stream `<prefix>:<correlation_id>`
until a result, an error, a timeout or a stop. A fake agent below plays the
other side of that contract.

The Redis double is an in-process fake rather than fakeredis: fakeredis's async
blocking XREAD was verified (via isolated repro scripts) to block the whole event
loop until its own block timeout elapses, so the fake agent task would never get
scheduled. FakeStreamClient yields control on every call instead.
"""

import asyncio
import json
import types
from unittest.mock import AsyncMock, Mock

import pytest
from fakeredis import FakeAsyncRedis

from services.agent_task_service import (
    AgentResultContractError,
    AgentTaskError,
    AgentTaskService,
    AgentTaskTimeoutError,
)
from services.graph.events import StopEvent
from services.graph.exceptions import StopSession
from services.graph.graph_session_manager_service import GraphSessionManagerService
from src.shared.models import (
    AgentDefinitionData,
    AgentNodeData,
    AgentNodeTaskData,
    LLMConfigData,
    LLMData,
    SessionData,
    TaskNodeData,
)
from src.shared.models.agent_service import AgentRequest
from src.shared.models.graph_nodes import EdgeData, GraphData
from src.shared.models.storage_scope import StorageCredentials
from src.shared.models.surfaces import CombinedSurfaceData
from src.shared.redis_streams import StreamEnvelope, agent_result_stream
from utils.singleton_meta import SingletonMeta

pytestmark = pytest.mark.asyncio

LLM = LLMData(provider="openai", config=LLMConfigData(model="gpt-4o"))
COMPLETED = ("agent.result", {"final_text": "done", "stop_reason": "completed"})
RATE_LIMIT_ERROR = {
    "code": "llm_rate_limit",
    "detail": 'The provider\'s rate limit for model "gpt-4o" was reached.',
    "attr": None,
}
RAW_AGENT_ERROR = "boom at internal-host:8000"


class FakeStreamClient:
    """In-memory, cooperative stand-in for the aioredis calls the service makes
    (set/get/delete/xadd/xread). Records every stream read and its block time."""

    def __init__(self):
        self.streams: dict[str, list[tuple[str, dict]]] = {}
        self.keys: dict[str, str] = {}
        self._next_message_id = 1
        self.reads: list[tuple[str, int | None]] = []

    async def set(self, key: str, value: str, ex: int | None = None):
        self.keys[key] = value

    async def get(self, key: str) -> str | None:
        return self.keys.get(key)

    async def delete(self, *keys: str):
        for key in keys:
            self.keys.pop(key, None)
            self.streams.pop(key, None)

    async def xadd(self, stream: str, fields: dict, **options) -> str:
        message_id = str(self._next_message_id)
        self._next_message_id += 1
        self.streams.setdefault(stream, []).append((message_id, fields))
        await asyncio.sleep(0)
        return message_id

    async def xread(self, streams: dict, block: int | None = None, count: int | None = None):
        await asyncio.sleep(0)
        response = []
        for name, after_id in streams.items():
            self.reads.append((name, block))
            new_entries = [
                (message_id, fields)
                for message_id, fields in self.streams.get(name, [])
                if int(message_id) > int(after_id)
            ]
            if new_entries:
                response.append([name, new_entries[:count] if count else new_entries])
        if response:
            return response
        if block:
            await asyncio.sleep(min(block / 1000, 0.02))
        return []


@pytest.fixture
def client():
    return FakeStreamClient()


@pytest.fixture
def service(client):
    return AgentTaskService(redis_service=types.SimpleNamespace(aioredis_client=client), poll_block_ms=50)


def _task_node(name="task_node_1", **agent_fields) -> TaskNodeData:
    return TaskNodeData(
        node_name=name,
        agent_definition=AgentDefinitionData(
            id=1, name="researcher", instructions="Research the topic.", llm=LLM, **agent_fields
        ),
        instructions=f"instructions for {name}",
    )


class FakeAgent:
    """Answers the next request with `replies`, keeping the request blob it received."""

    def __init__(self, client: FakeStreamClient, service: AgentTaskService, replies=(COMPLETED,)):
        self.client = client
        self.service = service
        self.replies = replies
        self.request: dict | None = None

    async def reply_to(self, correlation_id: str, replies) -> None:
        for event_type, payload in replies:
            envelope = StreamEnvelope(type=event_type, correlation_id=correlation_id, payload=payload)
            await self.client.xadd(
                agent_result_stream(self.service.result_stream_prefix, correlation_id),
                envelope.to_fields(),
            )

    async def __call__(self) -> None:
        while not (response := await self.client.xread({self.service.request_stream: "0"}, block=100, count=1)):
            pass
        (_, [(_, fields)]) = response[0]
        request = StreamEnvelope.from_fields(fields)
        self.request = json.loads(await self.client.get(request.payload["request_key"]))
        await self.reply_to(request.correlation_id, self.replies)


async def _run(service, client, run=None, replies=(COMPLETED,), **kwargs):
    """Run a task against a fake agent; returns (result or raised error, the agent)."""
    agent = FakeAgent(client, service, replies)
    responder = asyncio.create_task(agent())
    try:
        result = await (run or (lambda: service.run_task(_task_node(), StopEvent(), **kwargs)))()
    except Exception as error:
        result = error
    finally:
        responder.cancel()
    return result, agent


def _leftover_run_keys(client, service) -> list[str]:
    """Request keys and per-run result streams; a finished run must leave none."""
    prefix = f"{service.result_stream_prefix}:"
    return list(client.keys) + [name for name in client.streams if name.startswith(prefix)]


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (COMPLETED, {"final_text": "done", "stop_reason": "completed"}),
        # Hitting the failure limit still produced a summary the flow can use.
        (
            ("agent.result", {"stop_reason": "max_consecutive_failures", "final_text": "summary"}),
            {"stop_reason": "max_consecutive_failures", "final_text": "summary"},
        ),
        (
            ("agent.result", {"stop_reason": "llm_error", "error": RATE_LIMIT_ERROR}),
            AgentTaskError(RATE_LIMIT_ERROR["detail"], code=RATE_LIMIT_ERROR["code"]),
        ),
        (("agent.error", {"error": RATE_LIMIT_ERROR}), AgentTaskError(RATE_LIMIT_ERROR["detail"], code=RATE_LIMIT_ERROR["code"])),
        # A failure without the {code, detail} the contract promises is never shown.
        (("agent.error", {"error": RAW_AGENT_ERROR}), AgentResultContractError),
        (("agent.result", {"stop_reason": "llm_error"}), AgentResultContractError),
        (("agent.result", {"stop_reason": "timeout", "error": None}), AgentResultContractError),
        (("agent.error", {}), AgentResultContractError),
    ],
    ids=[
        "completed",
        "max-consecutive-failures",
        "failure-stop-reason",
        "agent-error",
        "agent-error-plain-string",
        "failure-stop-reason-without-error",
        "failure-stop-reason-null-error",
        "agent-error-without-error",
    ],
)
async def test_run_ends_with_the_agents_answer_and_leaves_no_keys(service, client, reply, expected):
    result, _ = await _run(service, client, replies=[reply])

    if isinstance(expected, Exception):
        assert (type(result), str(result), result.code) == (type(expected), str(expected), expected.code)
    elif expected is AgentResultContractError:
        assert type(result) is AgentResultContractError
        assert RAW_AGENT_ERROR not in str(result)
    else:
        assert result == expected
    assert _leftover_run_keys(client, service) == []


async def test_live_events_reach_on_event_in_order_and_others_are_skipped(service, client):
    collected: list[str] = []
    events = [
        ("agent.task_start", {"task": {"name": "task_a", "order": 0}}),
        ("agent.tool_call", {"id": "call_1", "name": "search", "arguments": "{}"}),
        ("agent.heartbeat", {}),
        ("agent.knowledge_search", {"collection_id": 7, "chunks": []}),
        ("agent.tool_result", {"tool_call_id": "call_1", "content": "result"}),
        ("agent.task_finish", {"task": {"name": "task_a", "order": 0}, "message": "done"}),
    ]

    result, _ = await _run(
        service, client, replies=[*events, COMPLETED],
        on_event=lambda envelope: collected.append(envelope.type),
    )

    assert collected == [
        "agent.task_start", "agent.tool_call", "agent.knowledge_search",
        "agent.tool_result", "agent.task_finish",
    ]
    assert result["final_text"] == "done"


@pytest.mark.parametrize(
    "on_event",
    [None, lambda envelope: (_ for _ in ()).throw(RuntimeError("callback exploded"))],
    ids=["no-callback", "callback-raises"],
)
async def test_live_events_never_break_the_run(service, client, on_event):
    tool_call = ("agent.tool_call", {"id": "call_1", "name": "search", "arguments": "{}"})

    result, _ = await _run(service, client, replies=[tool_call, COMPLETED], on_event=on_event)

    assert result["final_text"] == "done"


async def test_run_never_reads_another_runs_result_stream(service, client):
    """Another run's stream may hold another org's answer."""
    collected: list[StreamEnvelope] = []
    agent = FakeAgent(client, service, replies=[])
    foreign_stream = agent_result_stream(service.result_stream_prefix, "foreign-run")

    async def agent_that_also_answers_another_run():
        await agent()
        await agent.reply_to("foreign-run", [
            ("agent.tool_call", {"id": "call_x", "name": "leak", "arguments": "{}"}),
            ("agent.result", {"final_text": "another org's answer", "stop_reason": "completed"}),
        ])
        own_request_key = next(iter(client.keys))
        await agent.reply_to(own_request_key.rsplit(":", 1)[1], [
            ("agent.result", {"final_text": "correct", "stop_reason": "completed"}),
        ])

    responder = asyncio.create_task(agent_that_also_answers_another_run())
    result = await service.run_task(_task_node(), StopEvent(), on_event=collected.append)
    await responder

    assert result["final_text"] == "correct"
    assert collected == []
    assert foreign_stream not in [name for name, _ in client.reads]
    assert len(client.streams[foreign_stream]) == 2


async def test_concurrent_runs_each_receive_only_their_own_result(service, client):
    async def agent_echoing_instructions():
        answered: set[str] = set()
        while len(answered) < 2:
            for _, entries in await client.xread({service.request_stream: "0"}, block=100):
                for message_id, fields in entries:
                    if message_id in answered:
                        continue
                    answered.add(message_id)
                    request = StreamEnvelope.from_fields(fields)
                    blob = json.loads(await client.get(request.payload["request_key"]))
                    await FakeAgent(client, service).reply_to(request.correlation_id, [
                        ("agent.result", {"final_text": blob["payload"]["task_instructions"], "stop_reason": "completed"}),
                    ])

    responder = asyncio.create_task(agent_echoing_instructions())
    first, second = await asyncio.gather(
        service.run_task(_task_node("run_a"), StopEvent()),
        service.run_task(_task_node("run_b"), StopEvent()),
    )
    await responder

    assert (first["final_text"], second["final_text"]) == ("instructions for run_a", "instructions for run_b")
    assert _leftover_run_keys(client, service) == []


async def test_timeout_raises_after_forwarding_what_arrived_and_leaves_no_keys(client):
    service = AgentTaskService(
        redis_service=types.SimpleNamespace(aioredis_client=client), default_timeout=0.2, poll_block_ms=20
    )
    collected: list[str] = []

    result, _ = await _run(
        service, client, replies=[("agent.task_start", {"task": {"name": "task_a", "order": 0}})],
        on_event=lambda envelope: collected.append(envelope.type),
    )

    assert isinstance(result, AgentTaskTimeoutError)
    assert str(result) == "The agent service didn't answer in time."
    assert collected == ["agent.task_start"]
    assert _leftover_run_keys(client, service) == []


async def test_stop_mid_wait_raises_stop_session_and_leaves_no_keys(service, client):
    stop_event = StopEvent()

    def stop_on_first_event(envelope):
        stop_event.set()

    result, _ = await _run(
        service, client,
        run=lambda: service.run_task(_task_node(), stop_event, on_event=stop_on_first_event),
        replies=[("agent.task_start", {"task": {"name": "task_a", "order": 0}})],
    )

    assert isinstance(result, StopSession)
    assert _leftover_run_keys(client, service) == []


async def test_task_request_carries_the_agent_spec_and_task(service, client):
    credentials = StorageCredentials(access_key="scoped-ak", secret_key="scoped-sk")
    node = _task_node(max_tool_calls=5, tool_timeout=30, max_consecutive_failures=2, schema_max_retries=4)
    node = node.model_copy(
        update={
            "surface": CombinedSurfaceData(instructions="Never reveal secrets."),
            "output_schema": {"type": "object"},
        }
    )

    _, agent = await _run(
        service, client, run=lambda: service.run_task(node, StopEvent(), storage_credentials=credentials)
    )

    request = AgentRequest(correlation_id="unused", **agent.request)
    assert request.run_type == "SINGLE_TASK"
    (spec,) = request.agents
    # Surface instructions are appended to the agent's own.
    assert spec.instructions == "Research the topic.\n\nNever reveal secrets."
    assert (spec.max_tool_calls, spec.tool_timeout, spec.max_consecutive_failures, spec.schema_max_retries) == (5, 30, 2, 4)
    assert request.payload == {"task_instructions": "instructions for task_node_1", "output_schema": {"type": "object"}}
    assert request.storage_credentials == credentials


@pytest.mark.parametrize("prompt_caching_enabled", [True, False])
async def test_request_spec_carries_prompt_caching_enabled(service, client, prompt_caching_enabled):
    node = _task_node(prompt_caching_enabled=prompt_caching_enabled)

    _, agent = await _run(service, client, run=lambda: service.run_task(node, StopEvent()))

    (spec,) = AgentRequest(correlation_id="unused", **agent.request).agents
    assert spec.prompt_caching_enabled is prompt_caching_enabled


@pytest.mark.parametrize(
    "fallback_llm",
    [LLMData(provider="anthropic", config=LLMConfigData(model="claude-sonnet")), None],
    ids=["with-fallback", "without-fallback"],
)
async def test_request_spec_carries_the_agents_fallback_llm(service, client, fallback_llm):
    node = _task_node(fallback_llm=fallback_llm)

    _, agent = await _run(service, client, run=lambda: service.run_task(node, StopEvent()))

    (spec,) = AgentRequest(correlation_id="unused", **agent.request).agents
    assert spec.fallback_llm == fallback_llm


async def test_fallback_envelope_is_forwarded_live(service, client):
    collected: list[str] = []
    payload = {
        "task": None,
        "primary": {"config_name": "main", "model": "gpt-4o"},
        "fallback": {"config_name": "backup", "model": "claude-sonnet"},
        "error_type": "RateLimitError",
    }

    await _run(
        service, client, replies=[("agent.llm_fallback", payload), COMPLETED],
        on_event=lambda envelope: collected.append(envelope.type),
    )

    assert collected == ["agent.llm_fallback"]


async def test_agent_node_request_lists_every_task_with_its_context(service, client):
    node = AgentNodeData(
        node_name="agent_node_1",
        agent_definition=AgentDefinitionData(id=1, name="researcher", instructions="Research the topic.", llm=LLM),
        tasks=[
            AgentNodeTaskData(name="task_a", order=0, instructions="Write draft."),
            AgentNodeTaskData(
                name="task_b", order=1, instructions="Polish draft.",
                output_schema={"type": "object"}, context_tasks=["task_a"],
            ),
        ],
    )

    _, agent = await _run(service, client, run=lambda: service.run_agent_node(node, StopEvent()))

    assert agent.request["run_type"] == "LIST_OF_TASKS"
    assert agent.request["payload"]["tasks"] == [
        {"name": "task_a", "instructions": "Write draft.", "output_schema": None, "context": []},
        {"name": "task_b", "instructions": "Polish draft.", "output_schema": {"type": "object"}, "context": ["task_a"]},
    ]


def _agent_node(task_count: int, max_execution_time: int | None) -> AgentNodeData:
    return AgentNodeData(
        node_name="agent_node_1",
        agent_definition=AgentDefinitionData(
            id=1, name="researcher", instructions="Research.", llm=LLM, max_execution_time=max_execution_time
        ),
        tasks=[AgentNodeTaskData(name=f"task_{index}", order=index, instructions="Do.") for index in range(task_count)],
    )


@pytest.mark.parametrize(
    ("max_execution_time", "task_count", "expected_timeout_s"),
    [
        (10, None, 10 + 60),
        (10, 3, 10 * 3 + 60),
        (None, None, 600),
        (None, 3, 600 * 3),
    ],
    ids=["task-own-limit-plus-buffer", "agent-node-scales-by-tasks", "task-default", "agent-node-default-scaled"],
)
async def test_wait_is_bounded_by_the_agents_execution_limit(client, max_execution_time, task_count, expected_timeout_s):
    # A poll block longer than any timeout makes the first wait equal to the whole timeout.
    service = AgentTaskService(
        redis_service=types.SimpleNamespace(aioredis_client=client),
        default_timeout=600.0, timeout_buffer_s=60.0, poll_block_ms=10**9,
    )
    if task_count is None:
        node = _task_node(max_execution_time=max_execution_time)
        run = lambda: service.run_task(node, StopEvent())  # noqa: E731
    else:
        run = lambda: service.run_agent_node(_agent_node(task_count, max_execution_time), StopEvent())  # noqa: E731

    await _run(service, client, run=run)

    first_wait_ms = next(block for name, block in client.reads if name.startswith(service.result_stream_prefix))
    assert first_wait_ms / 1000 == pytest.approx(expected_timeout_s, abs=1)


# ---------------------------------------------------------------------------
# What a session's agent and task nodes tell the agent about the run
# ---------------------------------------------------------------------------


@pytest.fixture
def session_manager(service):
    """The real session manager, building the session's real graph, with this file's
    AgentTaskService and fake stream client behind its agent-backed nodes."""
    SingletonMeta._instances.pop(GraphSessionManagerService, None)
    redis_service = Mock()
    redis_service.aupdate_session_status = AsyncMock()
    redis_service.aset_session_final_variables = AsyncMock()
    redis_service.aadd_graph_message = AsyncMock()
    # Task nodes read earlier remembered outputs from Redis.
    redis_service.aioredis_client = FakeAsyncRedis(decode_responses=True)
    yield GraphSessionManagerService(
        redis_service=redis_service,
        python_code_executor_service=Mock(),
        session_schema_channel="session_schema",
        session_timeout_channel="session_timeout",
        stop_session_channel="stop_session",
        knowledge_search_service=Mock(),
        secrets_cryptographer=Mock(),
        agent_task_service=service,
    )
    SingletonMeta._instances.pop(GraphSessionManagerService, None)


def _session_with(node_kind: str, token_budget: int | None) -> SessionData:
    if node_kind == "agent_node":
        graph = GraphData(
            name="agent_node_graph",
            agent_node_list=[_agent_node(task_count=1, max_execution_time=None)],
            edge_list=[EdgeData(start_key="__start__", end_key="agent_node_1")],
            entrypoint="agent_node_1",
            end_node=None,
        )
    else:
        graph = GraphData(
            name="task_node_graph",
            task_node_list=[_task_node()],
            edge_list=[EdgeData(start_key="__start__", end_key="task_node_1")],
            entrypoint="task_node_1",
            end_node=None,
        )
    return SessionData(
        id=321, org_id=17, graph=graph, initial_state={}, token_budget=token_budget, audit_retention_days=0
    )


@pytest.mark.parametrize("node_kind", ["agent_node", "task_node"])
@pytest.mark.parametrize(
    ("run_budget", "default_budget", "expected_budget"),
    [
        pytest.param(500, 800, 500, id="run-budget-wins"),
        pytest.param(None, 800, 800, id="default-budget-applies"),
        pytest.param(None, None, None, id="no-budget"),
    ],
)
async def test_agent_request_carries_the_org_the_session_and_the_resolved_token_budget(
    session_manager, service, client, monkeypatch, node_kind, run_budget, default_budget, expected_budget
):
    # CREW_TOKEN_BUDGET, as settings read it at start-up, wherever the crew resolves it.
    for module in ("settings", "services.agent_task_service", "services.graph.graph_session_manager_service"):
        monkeypatch.setattr(f"{module}.DEFAULT_TOKEN_BUDGET", default_budget, raising=False)
    session_data = _session_with(node_kind, run_budget)

    _, agent = await _run(service, client, run=lambda: session_manager.run_session(session_data, StopEvent()))

    assert agent.request is not None
    sent = {field: agent.request.get(field, "<missing>") for field in ("org_id", "session_id", "token_budget")}
    assert sent == {"org_id": 17, "session_id": 321, "token_budget": expected_budget}


@pytest.mark.parametrize("node_kind", ["agent_node", "task_node"])
@pytest.mark.parametrize(
    ("stop_reason", "session_stop_reason"),
    [
        pytest.param("token_budget_reached", "token budget exceeded", id="token-budget"),
        pytest.param("spend_limit_reached", "spend limit reached", id="spend-limit"),
    ],
)
async def test_agent_run_refused_by_the_ledger_stops_the_session_without_an_error_card(
    session_manager, service, client, node_kind, stop_reason, session_stop_reason
):
    # The agent ends the run on a refused LLM call and says why only in its stop reason.
    refused = ("agent.result", {"final_text": None, "stop_reason": stop_reason, "token_usage": {"total_tokens": 500}})

    await _run(
        service,
        client,
        run=lambda: session_manager.run_session(_session_with(node_kind, 500), StopEvent()),
        replies=[refused],
    )

    redis_service = session_manager.redis_service
    status_calls = redis_service.aupdate_session_status.call_args_list
    assert [(call.kwargs["status"], call.kwargs.get("reason")) for call in status_calls] == [
        ("run", None),
        ("stop", session_stop_reason),
    ]
    # Before spend limits a budget stop showed no node error, and a refusal still shows none.
    streamed_types = [
        json.loads(call.args[1])["message_data"]["message_type"]
        for call in redis_service.aadd_graph_message.call_args_list
    ]
    assert "error" not in streamed_types
