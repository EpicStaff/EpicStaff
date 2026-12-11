"""SubGraphNode: runs a child flow on mapped input and writes its variables back.

Every test runs a real compiled child graph through `SubGraphNode.run()`; Python
nodes execute in-process through FakePythonCodeExecutorService.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from dotdict import DotDict
from langgraph.graph import StateGraph
from litellm.types.utils import ModelResponse, Usage
from loguru import logger

from models.state import State
from services.graph.events import StopEvent
from services.graph.exceptions import InvalidStatePathError, ReturnCodeError, StopSession
from src.shared.spend import SpendLimitReached, TokenBudgetReached
from clients.subflow_dispatch import COULD_NOT_START_MESSAGE, DispatchOutcome
from services.graph.graph_builder import SessionGraphBuilder
from services.graph.subgraphs.subgraph_node import SubGraphNode
from src.shared.models import (
    EdgeData,
    GraphData,
    KeyValueNodeData,
    PythonCodeData,
    PythonNodeData,
    SubGraphData,
)
from src.shared.models.ai_providers import LLMConfigData, LLMData
from src.shared.models.graph_nodes import (
    ClassificationConditionGroupData,
    ClassificationDecisionTableNodeData,
    PromptConfigData,
    SubGraphNodeData,
)
from tests.graph.test_graph_builder import FakePythonCodeExecutorService
from tests.secrets_cryptographer import TEST_SECRETS_CRYPTOGRAPHER

pytestmark = pytest.mark.asyncio

CHILD_OUTPUT = {"a": {"b": "sub"}, "new_var": 42}


def _python_child(code: str, input_map: dict | None = None) -> GraphData:
    return GraphData(
        name="child",
        entrypoint="produce",
        end_node=None,
        python_node_list=[
            PythonNodeData(
                node_name="produce",
                python_code=PythonCodeData(
                    code=code, entrypoint="main", global_kwargs={}
                ),
                input_map=input_map or {},
                output_variable_path="variables",
            )
        ],
        edge_list=[EdgeData(start_key="produce", end_key="__end__")],
    )


def _subgraph_node(
    child: GraphData,
    output_variable_path: str | None,
    input_map=None,
    audit_retention_days=0,
    separate_session: bool = False,
    session_id: int = 1,
    other_subgraphs: tuple[SubGraphData, ...] = (),
    **services,
) -> SubGraphNode:
    parent_builder = SimpleNamespace(
        **{
            "redis_service": None,
            "python_code_executor_service": FakePythonCodeExecutorService(),
            "knowledge_search_service": None,
            "agent_task_service": None,
            "key_value_client": None,
            "subflow_dispatch_client": None,
            "secrets_cryptographer": None,
            "token_budget": None,
            **services,
        }
    )
    return SubGraphNode(
        session_id=session_id,
        subgraph_node_data=SubGraphNodeData(
            id=1,
            node_name="sub_node",
            subgraph_id=7,
            separate_session=separate_session,
            input_map=input_map or {},
            output_variable_path=output_variable_path,
        ),
        unique_subgraph_list=[SubGraphData(id=7, data=child), *other_subgraphs],
        graph_builder=StateGraph(State),
        org_id=1,
        audit_retention_days=audit_retention_days,
        session_graph_builder=parent_builder,
        stop_event=StopEvent(),
    )


def _parent_state() -> dict:
    return {
        "variables": DotDict(
            {
                "a": {"b": "parent_value", "keep": "untouched"},
                "records": [{"name": "first"}, {"name": "second"}],
                "scalar": 1,
            }
        ),
        "state_history": [],
        "system_variables": {},
        "execution_counts": {},
    }


PARENT = {"a": {"b": "parent_value", "keep": "untouched"}, "records": [{"name": "first"}, {"name": "second"}], "scalar": 1}


@pytest.mark.parametrize(
    ("output_variable_path", "expected_variables"),
    [
        pytest.param(
            "variables.new_key", {**PARENT, "new_key": CHILD_OUTPUT}, id="new-key",
        ),
        pytest.param(
            "variables.a.b",
            {**PARENT, "a": {"b": CHILD_OUTPUT, "keep": "untouched"}},
            id="nested-path-replaced",
        ),
        pytest.param(
            # An existing object at the path is merged into, not replaced.
            "variables.a",
            {**PARENT, "a": {"b": "parent_value", "keep": "untouched", **CHILD_OUTPUT}},
            id="existing-object-merged",
        ),
        pytest.param(
            # Like a Python node: deep-merged into the parent, parent-only keys kept.
            "variables",
            {**PARENT, "a": {"b": "sub", "keep": "untouched"}, "new_var": 42},
            id="whole-variables-deep-merged",
        ),
    ],
)
async def test_child_variables_are_written_back_at_the_output_path(output_variable_path, expected_variables):
    node = _subgraph_node(_python_child(f"def main(): return {CHILD_OUTPUT!r}"), output_variable_path)
    state = _parent_state()

    updated = await node.run(state, writer=lambda message: None)

    assert updated["variables"].deep_dump() == expected_variables
    # The parent's own state is never mutated in place.
    assert state["variables"].deep_dump() == PARENT


@pytest.mark.parametrize("output_variable_path", ["variables", "variables.a", "variables.new_key"])
async def test_returned_variables_share_nothing_with_parent_state_or_history(output_variable_path):
    node = _subgraph_node(_python_child(f"def main(): return {CHILD_OUTPUT!r}"), output_variable_path)
    state = _parent_state()
    updated = await node.run(state, writer=lambda message: None)
    (history_item,) = updated["state_history"]
    history_before = DotDict(history_item["output"]).deep_dump()

    variables = updated["variables"]
    variables.a.b = "mutated"
    variables.records[0].name = "mutated"
    variables.records.append({"name": "third"})
    written = variables if output_variable_path == "variables" else variables[output_variable_path.split(".")[1]]
    written.a = {"b": "mutated"}

    assert state["variables"].deep_dump() == PARENT
    assert DotDict(history_item["output"]).deep_dump() == history_before
    # A history item travels with every later message; a variables snapshot would grow without bound.
    assert "variables" not in history_item


async def test_child_messages_are_tagged_with_the_subgraph_run():
    node = _subgraph_node(_python_child("def main(): return {'done': True}"), "variables.result")
    messages = []

    await node.run(_parent_state(), writer=messages.append)

    start, *inner, finish = messages
    run_id = start.message_data.subgraph_execution_id
    assert inner, "the child node's own messages must be forwarded"
    assert all(message.message_data["subgraph_execution_ids"] == [run_id] for message in inner)


async def test_start_and_finish_payloads_carry_the_subgraph_node_type():
    node = _subgraph_node(_python_child("def main(): return {'done': True}"), "variables.result")
    messages = []

    await node.run(_parent_state(), writer=messages.append)

    start, *inner, finish = messages
    assert start.to_payload()["node_type"] == "SUBGRAPH"
    assert finish.to_payload()["node_type"] == "SUBGRAPH"
    # The child's own rows keep the child node's type, not the wrapping subflow's.
    assert {message.to_payload()["node_type"] for message in inner} - {""} == {"PYTHON"}


async def test_compiled_child_is_reused_across_runs_with_fresh_state(monkeypatch):
    node = _subgraph_node(
        _python_child("def main(x): return {'doubled': x * 2}", input_map={"x": "variables.x"}),
        "variables.result",
        input_map={"x": "variables.x"},
    )
    compile_calls = []
    real_compile = SessionGraphBuilder.compile_from_schema

    def counting_compile(builder, session_data):
        compile_calls.append(session_data)
        return real_compile(builder, session_data)

    monkeypatch.setattr(SessionGraphBuilder, "compile_from_schema", counting_compile)
    state = _parent_state()
    state["variables"].x = 2

    first = await node.run(state, writer=lambda message: None)
    first["variables"].x = 5
    second = await node.run(first, writer=lambda message: None)

    assert len(compile_calls) == 1
    assert second["variables"].result.doubled == 10
    assert [item["output"]["doubled"] for item in second["state_history"]] == [4, 10]


async def test_child_flow_is_built_with_the_parents_audit_retention(monkeypatch):
    node = _subgraph_node(
        _python_child("def main(): return {'done': True}"), "variables.result", audit_retention_days=90
    )
    compiled_session_data = []
    real_compile = SessionGraphBuilder.compile_from_schema

    def recording_compile(builder, session_data):
        compiled_session_data.append(session_data)
        return real_compile(builder, session_data)

    monkeypatch.setattr(SessionGraphBuilder, "compile_from_schema", recording_compile)

    await node.run(_parent_state(), writer=lambda message: None)

    assert [session_data.audit_retention_days for session_data in compiled_session_data] == [90]


class FakeKeyValueClient:
    async def read(self, session_id, table_id, keys):
        return {"values": {key: f"stored {key}" for key in keys}, "table_name": "Customers"}


async def test_child_nodes_use_the_parents_services():
    """A child flow with a Key-Value node only runs if the parent's client is passed down."""
    child = GraphData(
        name="child",
        entrypoint="persist_1",
        end_node=None,
        key_value_node_list=[
            KeyValueNodeData(
                node_name="persist_1", key_value_table_id=3, mode="read",
                entries=[{"key": "k", "value": "variables.out"}], input_map={},
            )
        ],
        edge_list=[EdgeData(start_key="persist_1", end_key="__end__")],
    )
    node = _subgraph_node(child, "variables.result", key_value_client=FakeKeyValueClient())

    updated = await node.run(_parent_state(), writer=lambda message: None)

    assert updated["variables"].result.out == "stored k"


def _error_details(messages) -> list[str]:
    return [
        message.message_data.error["detail"]
        for message in messages
        if getattr(message.message_data, "message_type", None) == "error"
    ]


def _error_codes(messages) -> list[str]:
    return [
        message.message_data.error["code"]
        for message in messages
        if getattr(message.message_data, "message_type", None) == "error"
    ]


async def test_child_classification_table_decrypts_with_the_parents_cryptographer():
    """A CDT prompt in a child flow reaches its LLM with the plaintext key only if the
    parent's cryptographer is passed down."""
    child = GraphData(
        name="child",
        entrypoint="classify_1",
        end_node=None,
        classification_decision_table_node_list=[
            ClassificationDecisionTableNodeData(
                node_name="classify_1",
                condition_groups=[
                    ClassificationConditionGroupData(
                        group_name="row0", order=0, prompt_id="classify", next_node="__end__"
                    )
                ],
                prompts={
                    "classify": PromptConfigData(
                        prompt_text="Classify",
                        llm_data=LLMData(
                            provider="openai",
                            config=LLMConfigData(
                                model="gpt-4o-mini",
                                api_key=TEST_SECRETS_CRYPTOGRAPHER.encrypt("sk-plain"),
                            ),
                        ),
                        result_variable="label",
                    )
                },
            )
        ],
    )
    node = _subgraph_node(
        child, "variables.result", secrets_cryptographer=TEST_SECRETS_CRYPTOGRAPHER
    )
    reply = ModelResponse(
        model="gpt-4o-mini",
        choices=[{"message": {"role": "assistant", "content": '{"label": "x"}'}}],
        usage=Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
    )

    with patch("litellm.acompletion", new_callable=AsyncMock, return_value=reply) as completion:
        await node.run(_parent_state(), writer=lambda message: None)

    assert completion.call_args.kwargs["api_key"] == "sk-plain"


async def test_underscore_output_path_fails_before_the_child_flow_runs():
    node = _subgraph_node(_python_child("def main(): return {'done': True}"), "variables.__class__.status")
    state = _parent_state()
    messages = []

    with pytest.raises(InvalidStatePathError, match=r"'variables\.__class__\.status'"):
        await node.run(state, writer=messages.append)

    assert _error_details(messages) == [
        "Variable path 'variables.__class__.status' is not allowed: path segments cannot start with '_'."
    ]
    assert state["variables"].deep_dump() == PARENT


@pytest.fixture
def captured_logs():
    records: list[str] = []
    sink_id = logger.add(records.append, level="WARNING")
    yield records
    logger.remove(sink_id)


async def test_missing_child_flow_streams_the_fact():
    node = _subgraph_node(_python_child("def main(): return {}"), "variables.result")
    node.node_name = "Run B #1 #33"
    node.subgraph_data = None
    messages = []

    with pytest.raises(AttributeError):
        await node.run(_parent_state(), writer=messages.append)

    assert _error_details(messages) == ["Subflow node \"Run B #1\" couldn't start its flow."]
    assert _error_codes(messages) == ["subflow_failed"]


async def test_child_flow_that_cannot_be_built_streams_the_fact(monkeypatch, captured_logs):
    def failing_compile(builder, session_data):
        raise RuntimeError("compile failed at /opt/crew/secret_path.py")

    monkeypatch.setattr(SessionGraphBuilder, "compile_from_schema", failing_compile)
    node = _subgraph_node(_python_child("def main(): return {}"), "variables.result")
    node.node_name = "Run B #1 #33"
    messages = []

    with pytest.raises(RuntimeError):
        await node.run(_parent_state(), writer=messages.append)

    assert _error_details(messages) == ["Subflow node \"Run B #1\" couldn't start flow \"child\"."]
    assert any("/opt/crew/secret_path.py" in record for record in captured_logs)


async def test_child_flow_that_fails_streams_the_fact_after_the_childs_own_error():
    node = _subgraph_node(_python_child("def main(): raise ValueError('boom')"), "variables.result")
    node.node_name = "Run B #1 #33"
    messages = []

    with pytest.raises(ReturnCodeError):
        await node.run(_parent_state(), writer=messages.append)

    assert _error_details(messages)[-1] == "Subflow node \"Run B #1\" couldn't finish flow \"child\"."


class StoppingPythonCodeExecutorService:
    """Behaves like RunPythonCodeService when the session is stopped mid-run."""

    def __init__(self, stop: Exception):
        self.stop = stop

    async def run_code(self, *args, **kwargs):
        raise self.stop


@pytest.mark.parametrize(
    "stop",
    [
        pytest.param(StopSession(status="stop", reason="stopped by the user"), id="stop"),
        # A refused LLM call in the child stops the whole session, like a stop.
        pytest.param(TokenBudgetReached(1000, 1000), id="token-budget"),
        pytest.param(SpendLimitReached(), id="spend-limit"),
    ],
)
async def test_stop_inside_the_child_flow_streams_no_error_card(stop):
    node = _subgraph_node(
        _python_child("def main(): return {}"),
        "variables.result",
        python_code_executor_service=StoppingPythonCodeExecutorService(stop),
    )
    node.node_name = "Run B #1 #33"
    messages = []

    with pytest.raises(type(stop)):
        await node.run(_parent_state(), writer=messages.append)

    assert _error_details(messages) == []


async def test_output_path_that_does_not_exist_streams_the_fact():
    node = _subgraph_node(_python_child("def main(): return {'done': True}"), "variables.records[5]")
    node.node_name = "Run B #1 #33"
    state = _parent_state()
    messages = []

    with pytest.raises(InvalidStatePathError):
        await node.run(state, writer=messages.append)

    assert _error_details(messages) == [
        "Output path \"variables.records[5]\" of Subflow node \"Run B #1\" doesn't exist."
    ]
    assert _error_codes(messages) == ["invalid_state_path"]
    assert state["variables"].deep_dump() == PARENT


class FakeDispatchClient:
    def __init__(self, outcome: DispatchOutcome = DispatchOutcome(True, 42, None)):
        self.outcome = outcome
        self.calls: list[tuple[int, int, dict]] = []

    async def dispatch(self, session_id: int, node_id: int, input: dict) -> DispatchOutcome:
        self.calls.append((session_id, node_id, input))
        return self.outcome


def _dispatch_node(client, output_variable_path="crm", input_map=None, **kwargs) -> SubGraphNode:
    child = _python_child("def main(): return {'ran': True}")
    return _subgraph_node(
        child,
        output_variable_path,
        input_map=input_map,
        separate_session=True,
        subflow_dispatch_client=client,
        **kwargs,
    )


async def test_same_session_subflow_never_calls_the_dispatch_client():
    client = FakeDispatchClient()
    node = _subgraph_node(
        _python_child("def main(): return {'done': True}"),
        "variables.result",
        subflow_dispatch_client=client,
    )
    messages = []

    updated = await node.run(_parent_state(), writer=messages.append)

    assert client.calls == []
    assert [message.message_data.message_type for message in (messages[0], messages[-1])] == [
        "subgraph_start",
        "subgraph_finish",
    ]
    assert updated["variables"].result.done is True


async def test_dispatch_writes_the_outcome_without_running_the_child_flow():
    client = FakeDispatchClient(DispatchOutcome(True, 42, None))
    node = _dispatch_node(client, input_map={"x": "variables.scalar"})
    state = _parent_state()
    messages = []

    updated = await node.run(state, writer=messages.append)

    assert client.calls == [(1, 1, {"x": 1})]
    assert updated["variables"].crm.deep_dump() == {"started": True, "session_id": 42, "error": None}
    # One dispatch message and no subgraph_start or child node messages: the child never ran here.
    assert [message.message_data.message_type for message in messages] == ["subgraph_dispatch"]
    assert messages[0].message_data.child_session_id == 42
    assert state["variables"].deep_dump() == PARENT


async def test_dispatch_messages_get_consecutive_execution_orders():
    node = _dispatch_node(FakeDispatchClient())
    messages = []

    first = await node.run(_parent_state(), writer=messages.append)
    await node.run(first, writer=messages.append)

    assert [message.execution_order for message in messages] == [0, 1]


@pytest.mark.parametrize(
    ("client", "error"),
    [
        (FakeDispatchClient(DispatchOutcome(False, None, "dispatch limit reached")), "dispatch limit reached"),
        (None, COULD_NOT_START_MESSAGE),
    ],
    ids=["refused", "no-client"],
)
async def test_dispatch_that_did_not_start_writes_the_error_and_the_parent_continues(client, error):
    node = _dispatch_node(client)

    updated = await node.run(_parent_state(), writer=lambda message: None)

    assert updated["variables"].crm.deep_dump() == {
        "started": False,
        "session_id": None,
        "error": error,
    }


async def test_dispatch_without_output_path_writes_nothing():
    client = FakeDispatchClient()
    node = _dispatch_node(client, output_variable_path=None)

    updated = await node.run(_parent_state(), writer=lambda message: None)

    assert len(client.calls) == 1
    assert updated["variables"].deep_dump() == PARENT


async def test_dispatch_with_an_invalid_output_path_fails_before_calling_django():
    client = FakeDispatchClient()
    node = _dispatch_node(client, output_variable_path="variables.__class__.status")
    messages = []

    with pytest.raises(InvalidStatePathError):
        await node.run(_parent_state(), writer=messages.append)

    assert client.calls == []
    assert messages == []


async def test_dispatch_inside_inline_subflow_sends_root_session_id():
    client = FakeDispatchClient(DispatchOutcome(True, 77, None))
    inner = GraphData(
        name="inner",
        entrypoint="dispatch_node",
        end_node=None,
        subgraph_node_list=[
            SubGraphNodeData(
                id=5,
                node_name="dispatch_node",
                subgraph_id=8,
                separate_session=True,
                input_map={},
                output_variable_path="crm",
            )
        ],
        edge_list=[EdgeData(start_key="dispatch_node", end_key="__end__")],
    )
    dispatched_child = GraphData(name="dispatched", entrypoint="__end__", end_node=None)
    node = _subgraph_node(
        inner,
        "variables.result",
        session_id=99,
        other_subgraphs=(SubGraphData(id=8, data=dispatched_child),),
        subflow_dispatch_client=client,
    )
    messages = []

    updated = await node.run(_parent_state(), writer=messages.append)

    assert client.calls == [(99, 5, {})]
    assert updated["variables"].result.crm.deep_dump() == {
        "started": True,
        "session_id": 77,
        "error": None,
    }
    assert {message.session_id for message in messages} == {99}
