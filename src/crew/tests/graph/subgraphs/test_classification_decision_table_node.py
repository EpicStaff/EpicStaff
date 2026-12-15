"""
Tests for ClassificationDecisionTableNodeSubgraph.

Sandbox (RunPythonCodeService.run_code) is patched to execute the generated code
in-process so expression/manipulation logic is fully exercised.
LLM calls (litellm.acompletion) are replaced with AsyncMock.

NOTE: Patch `services.run_python_code_service.RunPythonCodeService`, the module path the
CDT subgraph and every other caller import; a second import path would be a second
class with its own singleton.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import litellm
import pytest
from dotdict import DotDict
from fakeredis import FakeAsyncRedis
from langgraph.graph import END, StateGraph
from litellm.types.utils import ModelResponse, Usage
from loguru import logger

from models.state import State
from services.graph.events import StopEvent

from src.crew.services.graph.subgraphs.classification_decision_table_node import (
    ClassificationDecisionTableNodeSubgraph,
)
from services.run_python_code_service import RunPythonCodeService
from src.shared.models.graph_nodes import (
    ClassificationConditionGroupData,
    ClassificationDecisionTableNodeData,
    PromptConfigData,
)
from src.shared.models import PythonCodeData
from src.shared.models.ai_providers import LLMConfigData, LLMData
from src.shared.models.sessions import TokenUsage
from src.shared.redis_keys import session_token_usage_key
from src.shared.redis_keys.org_spend import (
    org_spend_by_source_key,
    org_spend_limits_key,
    org_spend_period_key,
)
from src.shared.spend import SpendLimitReached, TokenBudgetReached
from src.shared.models.system_one import (
    NoulAnswer,
    SystemOneConfigData,
    SystemOneResult,
)
from src.shared.system_one.adapter import SYSTEM_ONE_ADAPTERS, SystemOneError
from src.shared.system_one.llm_adapter import LlmSystemOneAdapter
from src.shared.system_one.openai_adapter import OpenAIDecisionsAdapter
from src.shared.system_one.typesafe_adapter import TypeSafeAdapter
from utils.map_variables import map_variables_to_input
from tests.secrets_cryptographer import TEST_SECRETS_CRYPTOGRAPHER
from utils.singleton_meta import SingletonMeta


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_state(variables: dict | None = None, node_name: str = "cdt_node") -> State:
    """Build a minimal State with a nodes entry initialised for node_name."""
    vars_dict = variables or {}
    state: State = {
        "state_history": [],
        "variables": DotDict(vars_dict),
        "system_variables": {
            "nodes": {
                node_name: {
                    "result_node": None,
                    "default_node": None,
                    "execution_order": 0,
                }
            },
            "execution_order": 0,
        },
        "execution_counts": {},
    }
    return state


def make_llm_data() -> LLMData:
    return LLMData(
        provider="openai",
        config=LLMConfigData(model="gpt-4o-mini"),
    )


def make_node_data(
    node_name: str = "cdt_node",
    condition_groups: list[ClassificationConditionGroupData] | None = None,
    prompts: dict[str, PromptConfigData] | None = None,
    default_next_node: str | None = None,
    next_error_node: str | None = None,
) -> ClassificationDecisionTableNodeData:
    return ClassificationDecisionTableNodeData(
        node_name=node_name,
        condition_groups=condition_groups or [],
        prompts=prompts or {},
        default_next_node=default_next_node,
        next_error_node=next_error_node,
    )


def recording_redis_service() -> MagicMock:
    redis_service = MagicMock()
    redis_service.aadd_graph_message = AsyncMock()
    return redis_service


def make_subgraph(node_data: ClassificationDecisionTableNodeData) -> object:
    """Compile a ClassificationDecisionTableNodeSubgraph and return the compiled graph."""
    graph_builder = StateGraph(State)
    builder = ClassificationDecisionTableNodeSubgraph(
        session_id=1,
        node_data=node_data,
        graph_builder=graph_builder,
        stop_event=StopEvent(),
        secrets_cryptographer=TEST_SECRETS_CRYPTOGRAPHER,
        redis_service=recording_redis_service(),
    )
    return builder.build()


# ---------------------------------------------------------------------------
# Sandbox fake - executes generated code in-process
# ---------------------------------------------------------------------------


# Mirrors the module globals the sandbox's wrap_code sets up around user code
# (get_secret is left out: epicstaff_secrets only exists in the sandbox venv).
_SANDBOX_MODULE_PRELUDE = """
import errno
import os
import socket
import sys
import json
from dotdict import DotDict, DotObject, DotList
"""


async def fake_run_code(
    self,
    python_code_data,
    inputs,
    stop_event=None,
    additional_global_kwargs=None,
    storage_credentials=None,
):
    ns: dict = {}
    exec(_SANDBOX_MODULE_PRELUDE + python_code_data.code, ns)  # noqa: S102
    # wrap_code calls the entrypoint with DotDict-wrapped kwargs.
    ret = ns[python_code_data.entrypoint](**DotDict(inputs))
    return {
        "returncode": 0,
        "result_data": json.dumps(ret),
        "stderr": "",
        "execution_id": "test",
    }


async def fake_run_code_error(
    self,
    python_code_data,
    inputs,
    stop_event=None,
    additional_global_kwargs=None,
    storage_credentials=None,
):
    return {
        "returncode": 1,
        "result_data": "null",
        "stderr": "boom",
        "execution_id": "test",
    }


# ---------------------------------------------------------------------------
# Singleton reset fixture
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def reset_singleton():
    """Clear the RunPythonCodeService singleton before each test."""
    SingletonMeta._instances.pop(RunPythonCodeService, None)
    yield
    SingletonMeta._instances.pop(RunPythonCodeService, None)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def row(order, expression=None, next_node=None, **fields):
    return ClassificationConditionGroupData(
        group_name=f"row{order}", order=order, expression=expression, next_node=next_node, **fields
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("groups", "variables", "node_overrides", "expected_route", "expected_variables"),
    [
        pytest.param(
            [row(0, "True", "node_A", manipulation="variables.ran = 'row0'"),
             row(1, "True", "node_B", manipulation="variables.ran = 'row1'")],
            {"ran": None}, {}, "node_A", {"ran": "row0"},
            id="first-match-routes-and-later-rows-never-run",
        ),
        pytest.param(
            [row(0, "False", "node_A"), row(1, "True", "node_B")],
            {}, {}, "node_B", {},
            id="non-matching-row-falls-through",
        ),
        pytest.param(
            [row(0, "True", "node_A", continue_flag=True),
             row(1, "True", manipulation="variables.ran = 'row1'")],
            {"ran": None}, {}, "node_A", {"ran": None},
            id="explicit-route-is-terminal-even-with-continue",
        ),
        pytest.param(
            [row(0, "True", continue_flag=True, manipulation="variables.ran = ['row0']"),
             row(1, "True", "node_B", manipulation="variables.ran = variables.ran + ['row1']")],
            {"ran": []}, {}, "node_B", {"ran": ["row0", "row1"]},
            id="continue-without-route-runs-and-falls-through",
        ),
        pytest.param(
            [row(0, "False", "node_A")],
            {}, {"default_next_node": "default_node"}, "default_node", {},
            id="no-match-uses-default",
        ),
        pytest.param(
            [row(0, "False", "node_A")], {}, {}, END, {},
            id="no-match-no-default-ends",
        ),
        pytest.param(
            [row(0, "True", "hidden", dock_visible=False, manipulation="variables.ran = 'hidden'"),
             row(1, "True", "visible")],
            {"ran": None}, {}, "visible", {"ran": None},
            id="hidden-row-is-skipped",
        ),
        pytest.param(
            # A bare value means `field == value`; an operator prefix is applied to the field.
            [row(0, next_node="matched", field_expressions={"status": '"start"', "count": "> 5"})],
            {"status": "start", "count": 10}, {"default_next_node": "fallback"}, "matched", {},
            id="field-expressions-match",
        ),
        pytest.param(
            [row(0, next_node="matched", field_expressions={"status": '"start"', "count": "> 5"})],
            {"status": "end", "count": 3}, {"default_next_node": "fallback"}, "fallback", {},
            id="field-expressions-do-not-match",
        ),
        pytest.param(
            [row(0, "True", "done", field_manipulations={"score": "score + 10"},
                 manipulation="variables.label = 'updated'")],
            {"score": 5, "label": "original"}, {}, "done", {"score": 15, "label": "updated"},
            id="field-and-main-manipulations-write-back",
        ),
        pytest.param(
            [row(0, "True", "done", field_manipulations={"variables.score": "score + 1"})],
            {"score": 10}, {}, "done", {"score": 11},
            id="already-prefixed-field-manipulation",
        ),
    ],
)
async def test_routing(
    monkeypatch, groups, variables, node_overrides, expected_route, expected_variables
):
    monkeypatch.setattr(RunPythonCodeService, "run_code", fake_run_code, raising=True)
    subgraph = make_subgraph(make_node_data(condition_groups=groups, **node_overrides))

    result = await subgraph.ainvoke(make_state(variables))

    assert result["system_variables"]["nodes"]["cdt_node"]["result_node"] == expected_route
    assert {name: result["variables"][name] for name in expected_variables} == expected_variables
    assert "variables" not in result["variables"]


@pytest.mark.asyncio
async def test_prompt_with_output_schema_calls_llm_and_stores_result(monkeypatch):
    """Prompt with output_schema: acompletion called with json_schema response_format;
    parsed dict stored at result_variable; variable_mappings extract field into state var."""
    monkeypatch.setattr(RunPythonCodeService, "run_code", fake_run_code, raising=True)

    output_schema = {
        "type": "object",
        "properties": {"label": {"type": "string"}},
        "required": ["label"],
    }

    prompt_config = PromptConfigData(
        prompt_text="Classify the following: {text}",
        llm_data=make_llm_data(),
        output_schema=output_schema,
        result_variable="classification_result",
        variable_mappings={"extracted_label": "label"},
    )

    groups = [
        ClassificationConditionGroupData(
            group_name="prompt_row",
            expression="True",
            prompt_id="classify",
            next_node="after_prompt",
            continue_flag=False,
            order=0,
        ),
    ]
    node_data = make_node_data(
        condition_groups=groups,
        prompts={"classify": prompt_config},
    )
    subgraph = make_subgraph(node_data)
    state = make_state({"text": "hello world"})

    mock_response = MagicMock()
    mock_response.usage.total_tokens = 42
    mock_response.usage.prompt_tokens = 20
    mock_response.usage.completion_tokens = 22
    mock_response.choices = [MagicMock()]
    mock_response.choices[0].message.content = '{"label": "positive"}'

    with patch("litellm.acompletion", new_callable=AsyncMock) as mock_completion:
        mock_completion.return_value = mock_response

        result = await subgraph.ainvoke(state)

        assert mock_completion.called
        call_kwargs = mock_completion.call_args.kwargs
        response_format = call_kwargs.get("response_format") or {}
        assert response_format.get("type") == "json_schema"

    assert result["variables"]["classification_result"] == {"label": "positive"}
    assert result["variables"]["extracted_label"] == "positive"
    assert (
        result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "after_prompt"
    )


async def run_prompt_row_and_capture_acompletion_kwargs(
    monkeypatch, llm_config: LLMConfigData, provider: str = "openai"
) -> dict:
    monkeypatch.setattr(RunPythonCodeService, "run_code", fake_run_code, raising=True)
    prompt_config = PromptConfigData(
        prompt_text="Classify the following: {text}",
        llm_data=LLMData(provider=provider, config=llm_config),
        output_schema={
            "type": "object",
            "properties": {"label": {"type": "string"}},
            "required": ["label"],
        },
        result_variable="classification_result",
    )
    groups = [
        ClassificationConditionGroupData(
            group_name="prompt_row",
            expression="True",
            prompt_id="classify",
            next_node="after_prompt",
            continue_flag=False,
            order=0,
        ),
    ]
    subgraph = make_subgraph(
        make_node_data(condition_groups=groups, prompts={"classify": prompt_config})
    )

    mock_response = MagicMock()
    mock_response.usage.total_tokens = 1
    mock_response.usage.prompt_tokens = 1
    mock_response.usage.completion_tokens = 0
    mock_response.choices = [MagicMock()]
    mock_response.choices[0].message.content = '{"label": "positive"}'

    with patch("litellm.acompletion", new_callable=AsyncMock) as mock_completion:
        mock_completion.return_value = mock_response
        await subgraph.ainvoke(make_state({"text": "hello world"}))

    assert mock_completion.call_count == 1
    return mock_completion.call_args.kwargs


@pytest.mark.asyncio
async def test_prompt_llm_call_forwards_reasoning_effort(monkeypatch):
    call_kwargs = await run_prompt_row_and_capture_acompletion_kwargs(
        monkeypatch,
        LLMConfigData(
            model="gpt-5-mini", parameters={"reasoning_effort": "high", "temperature": 0.2}
        ),
    )

    assert call_kwargs["reasoning_effort"] == "high"
    assert call_kwargs["temperature"] == 0.2
    assert call_kwargs["model"] == "gpt-5-mini"


@pytest.mark.asyncio
async def test_prompt_llm_call_omits_unset_generation_params(monkeypatch):
    call_kwargs = await run_prompt_row_and_capture_acompletion_kwargs(
        monkeypatch, LLMConfigData(model="gpt-4o-mini")
    )

    for unset_param in (
        "reasoning_effort",
        "temperature",
        "top_p",
        "stop",
        "max_tokens",
        "presence_penalty",
        "frequency_penalty",
        "logit_bias",
        "seed",
        "timeout",
    ):
        assert unset_param not in call_kwargs
    assert call_kwargs["stream"] is False
    assert call_kwargs["response_format"]["type"] == "json_schema"


@pytest.mark.asyncio
async def test_prompt_llm_call_drops_sampling_params_anthropic_rejects_with_thinking(
    monkeypatch,
):
    call_kwargs = await run_prompt_row_and_capture_acompletion_kwargs(
        monkeypatch,
        LLMConfigData(
            model="claude-sonnet-4-6",
            parameters={"temperature": 0.5, "top_p": 0.9, "reasoning_effort": "high"},
        ),
        provider="anthropic",
    )

    assert call_kwargs["model"] == "anthropic/claude-sonnet-4-6"
    assert call_kwargs["reasoning_effort"] == "high"
    assert "temperature" not in call_kwargs
    assert "top_p" not in call_kwargs


async def fake_run_code_raises(
    self,
    python_code_data,
    inputs,
    stop_event=None,
    additional_global_kwargs=None,
    storage_credentials=None,
):
    raise RuntimeError("sandbox unreachable")


_FAILING_CODE = PythonCodeData(
    code="def main(): pass", entrypoint="main"
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "run_code, expression, node_data_overrides, expected_route",
    [
        (fake_run_code_error, "True", {}, "error_node"),
        (fake_run_code_raises, "True", {}, "error_node"),
        (fake_run_code_error, None, {"pre_python_code": _FAILING_CODE}, "error_node"),
        (fake_run_code_error, None, {"post_python_code": _FAILING_CODE}, "error_node"),
        (fake_run_code_error, "True", {"next_error_node": None}, END),
    ],
    ids=[
        "condition-error",
        "condition-unexpected-error",
        "pre-computation",
        "post-computation",
        "no-error-node-ends",
    ],
)
async def test_error_route_emits_finish_after_error(
    monkeypatch, run_code, expression, node_data_overrides, expected_route
):
    """Every error route closes the CDT run with a finish message, so the UI stops
    grouping the next node's messages under the CDT."""
    monkeypatch.setattr(RunPythonCodeService, "run_code", run_code, raising=True)

    groups = [
        ClassificationConditionGroupData(
            group_name="row1", expression=expression, continue_flag=False, order=0
        ),
    ]
    node_data = make_node_data(
        condition_groups=groups, next_error_node="error_node"
    ).model_copy(update=node_data_overrides)
    redis_service = recording_redis_service()
    subgraph = ClassificationDecisionTableNodeSubgraph(
        session_id=1,
        node_data=node_data,
        graph_builder=StateGraph(State),
        stop_event=StopEvent(),
        secrets_cryptographer=TEST_SECRETS_CRYPTOGRAPHER,
        redis_service=redis_service,
    ).build()

    result = await subgraph.ainvoke(make_state())

    messages = published_messages(redis_service)
    message_types = [message["message_type"] for message in messages]
    assert message_types[0] == "start"
    assert message_types[-2:] == ["error", "finish"]
    assert messages[-1]["output"] == expected_route
    assert result["system_variables"]["nodes"]["cdt_node"]["result_node"] == expected_route


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("node_data_overrides", "expected_details"),
    [
        ({"pre_python_code": _FAILING_CODE}, "Pre-computation code: boom"),
        ({"post_python_code": _FAILING_CODE}, "Post-computation code: boom"),
    ],
    ids=["pre-computation", "post-computation"],
)
async def test_computation_code_error_shows_the_users_stderr_after_the_code_it_came_from(
    monkeypatch, node_data_overrides, expected_details
):
    monkeypatch.setattr(RunPythonCodeService, "run_code", fake_run_code_error, raising=True)
    node_data = make_node_data(next_error_node="error_node").model_copy(update=node_data_overrides)
    subgraph, redis_service = build_subgraph_with_redis(node_data)

    await subgraph.ainvoke(make_state())

    assert first_error_message(redis_service)["error"]["detail"] == expected_details


# ---------------------------------------------------------------------------
# Batched condition evaluation
# ---------------------------------------------------------------------------


def record_run_code(monkeypatch) -> list[dict]:
    """Patch run_code with fake_run_code and return the inputs of every call."""
    calls: list[dict] = []

    async def recording_run_code(
        self,
        python_code_data,
        inputs,
        stop_event=None,
        additional_global_kwargs=None,
        storage_credentials=None,
    ):
        calls.append(inputs)
        return await fake_run_code(self, python_code_data, inputs, stop_event)

    monkeypatch.setattr(RunPythonCodeService, "run_code", recording_run_code, raising=True)
    return calls


def expression_batch_calls(calls: list[dict]) -> list[dict]:
    return [inputs for inputs in calls if "expressions" in inputs]


def build_subgraph_with_redis(node_data: ClassificationDecisionTableNodeData):
    redis_service = recording_redis_service()
    subgraph = ClassificationDecisionTableNodeSubgraph(
        session_id=1,
        node_data=node_data,
        graph_builder=StateGraph(State),
        stop_event=StopEvent(),
        secrets_cryptographer=TEST_SECRETS_CRYPTOGRAPHER,
        redis_service=redis_service,
    ).build()
    return subgraph, redis_service


def published_messages(redis_service: MagicMock) -> list[dict]:
    return [
        json.loads(added.args[1])["message_data"]
        for added in redis_service.aadd_graph_message.await_args_list
    ]


@pytest.mark.asyncio
async def test_non_matching_rows_before_match_share_one_sandbox_call(monkeypatch):
    calls = record_run_code(monkeypatch)
    groups = [
        ClassificationConditionGroupData(
            group_name=f"miss{index}",
            expression="count > 100",
            next_node="wrong",
            order=index,
        )
        for index in range(3)
    ] + [
        ClassificationConditionGroupData(
            group_name="hit", expression="count == 7", next_node="node_hit", order=3
        ),
    ]
    subgraph, redis_service = build_subgraph_with_redis(
        make_node_data(condition_groups=groups)
    )

    result = await subgraph.ainvoke(make_state({"count": 7}))

    assert result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "node_hit"
    assert len(calls) == 1
    assert len(calls[0]["expressions"]) == 4
    condition_results = [
        (message["group_name"], message["result"])
        for message in published_messages(redis_service)
        if message["message_type"] == "condition_group"
    ]
    assert condition_results == [
        ("miss0", False),
        ("miss1", False),
        ("miss2", False),
        ("hit", True),
    ]


@pytest.mark.asyncio
async def test_broken_expressions_after_the_match_are_never_evaluated(monkeypatch):
    calls = record_run_code(monkeypatch)
    groups = [
        ClassificationConditionGroupData(
            group_name="hit", expression="True", next_node="node_A", order=0
        ),
        ClassificationConditionGroupData(
            group_name="syntax_error", expression="this is (( not python", order=1
        ),
        ClassificationConditionGroupData(
            group_name="name_error", expression="undefined_name == 1", order=2
        ),
    ]
    subgraph, redis_service = build_subgraph_with_redis(
        make_node_data(condition_groups=groups, next_error_node="error_node")
    )

    result = await subgraph.ainvoke(make_state())

    assert result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "node_A"
    assert len(calls) == 1
    message_types = [
        message["message_type"] for message in published_messages(redis_service)
    ]
    assert "error" not in message_types
    assert message_types.count("condition_group") == 1


@pytest.mark.asyncio
async def test_broken_expression_before_match_routes_to_error_after_earlier_rows(
    monkeypatch,
):
    record_run_code(monkeypatch)
    groups = [
        ClassificationConditionGroupData(
            group_name="miss", expression="False", next_node="wrong", order=0
        ),
        ClassificationConditionGroupData(
            group_name="broken",
            expression="undefined_name > 1",
            next_node="wrong",
            order=1,
        ),
        ClassificationConditionGroupData(
            group_name="would_hit", expression="True", next_node="wrong", order=2
        ),
    ]
    subgraph, redis_service = build_subgraph_with_redis(
        make_node_data(condition_groups=groups, next_error_node="error_node")
    )

    result = await subgraph.ainvoke(make_state())

    assert (
        result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "error_node"
    )
    messages = published_messages(redis_service)
    assert [message["message_type"] for message in messages] == [
        "start",
        "condition_group",
        "error",
        "finish",
    ]
    assert messages[1]["group_name"] == "miss"
    assert messages[1]["result"] is False
    assert messages[2]["error"]["detail"] == (
        "Condition \"broken\": NameError: name 'undefined_name' is not defined"
    )


@pytest.mark.asyncio
async def test_non_boolean_expression_routes_to_error(monkeypatch):
    record_run_code(monkeypatch)
    groups = [
        ClassificationConditionGroupData(
            group_name="not_bool", expression="42", next_node="wrong", order=0
        ),
    ]
    subgraph, redis_service = build_subgraph_with_redis(
        make_node_data(condition_groups=groups, next_error_node="error_node")
    )

    result = await subgraph.ainvoke(make_state())

    assert (
        result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "error_node"
    )
    error_message = next(
        message
        for message in published_messages(redis_service)
        if message["message_type"] == "error"
    )
    assert error_message["error"]["detail"] == "Condition \"not_bool\" didn't give true or false."


@pytest.mark.asyncio
async def test_continue_row_manipulation_is_seen_by_the_next_batch(monkeypatch):
    calls = record_run_code(monkeypatch)
    groups = [
        ClassificationConditionGroupData(
            group_name="advance",
            expression='stage == "first"',
            manipulation='variables.stage = "second"',
            continue_flag=True,
            order=0,
        ),
        ClassificationConditionGroupData(
            group_name="still_first",
            expression='stage == "first"',
            next_node="wrong",
            order=1,
        ),
        ClassificationConditionGroupData(
            group_name="now_second",
            expression='stage == "second"',
            next_node="node_B",
            order=2,
        ),
    ]
    subgraph, _ = build_subgraph_with_redis(make_node_data(condition_groups=groups))

    result = await subgraph.ainvoke(make_state({"stage": "first"}))

    assert result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "node_B"
    assert result["variables"]["stage"] == "second"
    batches = expression_batch_calls(calls)
    assert [len(batch["expressions"]) for batch in batches] == [3, 2]
    assert [batch["variables"]["stage"] for batch in batches] == ["first", "second"]


@pytest.mark.asyncio
async def test_row_without_expression_matches_without_a_sandbox_call(monkeypatch):
    calls = record_run_code(monkeypatch)
    groups = [
        ClassificationConditionGroupData(
            group_name="miss", expression="False", next_node="wrong", order=0
        ),
        ClassificationConditionGroupData(
            group_name="catch_all", next_node="node_C", order=1
        ),
    ]
    subgraph, _ = build_subgraph_with_redis(make_node_data(condition_groups=groups))

    result = await subgraph.ainvoke(make_state())

    assert result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "node_C"
    assert [batch["expressions"] for batch in calls] == [["(False)"]]


@pytest.mark.asyncio
async def test_expression_can_use_sandbox_module_globals(monkeypatch):
    record_run_code(monkeypatch)
    groups = [
        ClassificationConditionGroupData(
            group_name="json_row",
            expression='json.loads(payload)["kind"] == "order" and DotDict is not None',
            next_node="node_order",
            order=0,
        ),
    ]
    subgraph, _ = build_subgraph_with_redis(make_node_data(condition_groups=groups))

    result = await subgraph.ainvoke(make_state({"payload": '{"kind": "order"}'}))

    assert (
        result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "node_order"
    )


@pytest.mark.asyncio
async def test_mutation_in_one_row_does_not_leak_into_the_next_row(monkeypatch):
    calls = record_run_code(monkeypatch)
    groups = [
        ClassificationConditionGroupData(
            group_name="mutates",
            expression="bool(items.append(1))",
            next_node="wrong",
            order=0,
        ),
        ClassificationConditionGroupData(
            group_name="sees_original",
            expression="len(items) == 0",
            next_node="node_clean",
            order=1,
        ),
    ]
    subgraph, _ = build_subgraph_with_redis(make_node_data(condition_groups=groups))

    result = await subgraph.ainvoke(make_state({"items": []}))

    assert (
        result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "node_clean"
    )
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_exit_in_expression_is_reported_against_its_row(monkeypatch):
    record_run_code(monkeypatch)
    groups = [
        ClassificationConditionGroupData(
            group_name="miss", expression="False", next_node="wrong", order=0
        ),
        ClassificationConditionGroupData(
            group_name="exits", expression="exit(3)", next_node="wrong", order=1
        ),
    ]
    subgraph, redis_service = build_subgraph_with_redis(
        make_node_data(condition_groups=groups, next_error_node="error_node")
    )

    result = await subgraph.ainvoke(make_state())

    assert (
        result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "error_node"
    )
    error_message = next(
        message
        for message in published_messages(redis_service)
        if message["message_type"] == "error"
    )
    assert error_message["error"]["detail"] == 'Condition "exits": SystemExit: 3'


# ---------------------------------------------------------------------------
# Input map path resolution
# ---------------------------------------------------------------------------


_NOOP_CODE = PythonCodeData(code="def main(**inputs):\n    return None", entrypoint="main")

INPUT_MAP_VARIABLES = {
    "user": {"name": "Ann"},
    "index": 1,
    "messages": [{"text": "first"}, {"text": "second"}],
    "attr_name": "_domain_key",
    "_domain_key": "domain value",
    "by_name": {"Bob": 1},
    "big_index": 5,
}


async def run_pre_computation_input_map(monkeypatch, input_map: dict, **node_overrides):
    """Run a table whose pre-computation maps `input_map`; return sandbox inputs, result, Redis."""
    calls = record_run_code(monkeypatch)
    node_data = make_node_data(next_error_node="error_node").model_copy(
        update={"pre_python_code": _NOOP_CODE, "pre_input_map": input_map, **node_overrides}
    )
    subgraph, redis_service = build_subgraph_with_redis(node_data)
    result = await subgraph.ainvoke(make_state(INPUT_MAP_VARIABLES))
    return calls, result, redis_service


def error_details(redis_service: MagicMock) -> list[str]:
    return [
        message["error"]["detail"]
        for message in published_messages(redis_service)
        if message["message_type"] == "error"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mapped_path", "expected"),
    [
        pytest.param("variables.missing|null", None, id="null-default"),
        pytest.param("variables.missing|None", None, id="none-default-any-case"),
        pytest.param("variables.missing|true", True, id="true-default"),
        pytest.param("variables.missing|FALSE", False, id="false-default-any-case"),
        pytest.param("variables.missing|0", 0, id="digits-default"),
        pytest.param("variables.missing|text", "text", id="text-default"),
        pytest.param("variables.missing|-1", "-1", id="signed-number-default-is-text"),
        pytest.param("variables.missing|a|b", "a|b", id="default-runs-to-the-end"),
        pytest.param("variables.user.missing.deeper|7", 7, id="default-for-missing-parent"),
        pytest.param("variables.user.name|fallback", "Ann", id="found-value-wins-over-default"),
        pytest.param("variables.user", {"name": "Ann"}, id="nested-value-as-plain-data"),
        pytest.param("variables.messages[1].text", "second", id="literal-index"),
    ],
)
async def test_input_map_path_reads_the_same_as_in_a_regular_node(
    monkeypatch, mapped_path, expected
):
    calls, result, _ = await run_pre_computation_input_map(monkeypatch, {"value": mapped_path})

    assert calls == [{"value": expected}]
    assert result_node(result) == END
    regular_node_input = map_variables_to_input(
        DotDict(INPUT_MAP_VARIABLES), {"value": mapped_path}
    )
    assert regular_node_input == {"value": expected}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mapped_path", "expected"),
    [
        pytest.param("variables.messages[variables.index].text", "second", id="dynamic-index"),
        # The key comes from flow data and is looked up as an item, never as an attribute,
        # so an underscore in it is not refused.
        pytest.param("variables[variables.attr_name]", "domain value", id="dynamic-key"),
        pytest.param(
            "variables.messages[variables.missing].text|null", None, id="missing-dynamic-key"
        ),
        pytest.param(
            "variables.by_name[variables.user.name].inbox|null",
            None,
            id="dynamic-key-not-in-the-mapping-takes-the-default",
        ),
        pytest.param(
            "variables.nope[variables.index]|null",
            None,
            id="missing-name-before-a-dynamic-key-takes-the-default",
        ),
        pytest.param("session_id", 1, id="session-id-root"),
        pytest.param("node_name", "cdt_node", id="node-name-root"),
        pytest.param(
            "system_variables.nodes.cdt_node.execution_order", 0, id="system-variables-root"
        ),
    ],
)
async def test_input_map_path_reads_table_only_roots_and_dynamic_keys(
    monkeypatch, mapped_path, expected
):
    calls, result, _ = await run_pre_computation_input_map(monkeypatch, {"value": mapped_path})

    assert calls == [{"value": expected}]
    assert result_node(result) == END


def _not_found(path: str) -> str:
    return (
        f"Pre-computation input map entry 'value': variable path '{path}' was not found and "
        f"has no default (write '{path}|null' to allow a missing value)."
    )


def _missing_index(path: str) -> str:
    return (
        f"Pre-computation input map entry 'value': variable path '{path}' reads a list index "
        "that its value does not have."
    )


def _refused_bracket(path: str) -> str:
    return (
        f"Pre-computation input map entry 'value': Variable path '{path}' is not allowed: a "
        "bracket holds either a list index such as [0] or one variable path such as "
        "[variables.index], with no brackets, signs or '|' inside."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mapped_path", "expected_error"),
    [
        pytest.param("variables.missing", _not_found("variables.missing"), id="missing"),
        pytest.param(
            "variables.user.missing.deeper",
            _not_found("variables.user.missing.deeper"),
            id="missing-parent",
        ),
        pytest.param("unknown.value", _not_found("unknown.value"), id="unknown-root"),
        pytest.param(
            "variables.messages[variables.missing].text",
            _not_found("variables.messages[variables.missing].text"),
            id="missing-dynamic-key-path",
        ),
        # A default covers a missing name or mapping key, not a missing list index.
        pytest.param(
            "variables.messages[5].text|null",
            _missing_index("variables.messages[5].text"),
            id="index-out-of-range",
        ),
        pytest.param(
            "variables.messages[variables.big_index].text|null",
            _missing_index("variables.messages[variables.big_index].text"),
            id="dynamic-index-out-of-range",
        ),
        pytest.param(
            "variables.by_name[variables.user.name]",
            _not_found("variables.by_name[variables.user.name]"),
            id="dynamic-key-not-in-the-mapping",
        ),
        # With no segment the whole state would be read; a default does not rescue it.
        pytest.param(
            "",
            "Pre-computation input map entry 'value' has no variable path.",
            id="empty-path",
        ),
        pytest.param(
            "|null",
            "Pre-computation input map entry 'value' has no variable path.",
            id="empty-path-with-default",
        ),
        pytest.param(
            "variables.__class__|null",
            "Pre-computation input map entry 'value': Variable path 'variables.__class__' is "
            "not allowed: path segments cannot start with '_'.",
            id="underscore-segment",
        ),
        pytest.param(
            "variables.messages[variables._index]",
            "Pre-computation input map entry 'value': Variable path "
            "'variables.messages[variables._index]' is not allowed: path segments cannot "
            "start with '_'.",
            id="underscore-segment-in-dynamic-key",
        ),
        pytest.param(
            "variables.update",
            "Pre-computation input map entry 'value': Variable path 'variables.update' reads a "
            "built-in method instead of flow data: either the path goes past a text, number or "
            "list value, or a segment is named like a method (such as 'items' or 'update') — "
            "rename that variable.",
            id="method",
        ),
    ],
)
async def test_unreadable_input_map_path_routes_to_the_error_node_without_a_sandbox_call(
    monkeypatch, mapped_path, expected_error
):
    calls, result, redis_service = await run_pre_computation_input_map(
        monkeypatch, {"value": mapped_path}
    )

    assert calls == []
    assert error_details(redis_service) == [expected_error]
    assert result_node(result) == "error_node"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mapped_path", "refused_path"),
    [
        pytest.param(
            "variables.messages[variables.by_name[variables.user.name]]",
            "variables.messages[variables.by_name[variables.user.name]]",
            id="nested-dynamic-key",
        ),
        pytest.param(
            "variables.messages[variables.ids[0]]",
            "variables.messages[variables.ids[0]]",
            id="index-inside-a-dynamic-key",
        ),
        pytest.param("variables.messages[-1]", "variables.messages[-1]", id="negative-index"),
        # The default starts at the first '|', so the bracket is left open.
        pytest.param(
            "variables.messages[variables.index|0]",
            "variables.messages[variables.index",
            id="default-inside-a-bracket",
        ),
    ],
)
async def test_unsupported_bracket_in_an_input_map_path_is_refused(
    monkeypatch, mapped_path, refused_path
):
    calls, result, redis_service = await run_pre_computation_input_map(
        monkeypatch, {"value": mapped_path}
    )

    assert calls == []
    assert error_details(redis_service) == [_refused_bracket(refused_path)]
    assert result_node(result) == "error_node"


@pytest.mark.asyncio
@pytest.mark.parametrize("mapped_path", ["[variables.k]|null", ".[variables.k]"])
@pytest.mark.parametrize("root_name", ["variables", "system_variables"])
async def test_input_map_path_starting_with_a_dynamic_key_is_refused(
    monkeypatch, mapped_path, root_name
):
    # Otherwise the value of `variables.k`, which may come from a webhook, picks a whole root.
    calls = record_run_code(monkeypatch)
    node_data = make_node_data(next_error_node="error_node").model_copy(
        update={"pre_python_code": _NOOP_CODE, "pre_input_map": {"value": mapped_path}}
    )
    subgraph, redis_service = build_subgraph_with_redis(node_data)

    result = await subgraph.ainvoke(make_state({"k": root_name, "secret": "flow data"}))

    path = mapped_path.split("|")[0]
    assert calls == []
    assert error_details(redis_service) == [
        f"Pre-computation input map entry 'value': Variable path '{path}' is not allowed: it "
        "must start with a variable name, such as variables.messages[variables.index], not "
        "with a bracket."
    ]
    assert result_node(result) == "error_node"


@pytest.mark.asyncio
async def test_unreadable_input_map_path_without_an_error_node_ends_the_table(monkeypatch):
    calls, result, redis_service = await run_pre_computation_input_map(
        monkeypatch, {"value": "variables.missing"}, next_error_node=None
    )

    assert calls == []
    assert error_details(redis_service) == [_not_found("variables.missing")]
    assert result_node(result) == END


@pytest.mark.asyncio
async def test_unreadable_post_computation_input_map_path_routes_to_the_error_node(monkeypatch):
    calls = record_run_code(monkeypatch)
    node_data = make_node_data(
        condition_groups=[row(0, next_node="matched")], next_error_node="error_node"
    ).model_copy(
        update={"post_python_code": _NOOP_CODE, "post_input_map": {"value": "variables.missing"}}
    )
    subgraph, redis_service = build_subgraph_with_redis(node_data)

    result = await subgraph.ainvoke(make_state())

    assert calls == []
    assert error_details(redis_service) == [
        "Post-computation input map entry 'value': variable path 'variables.missing' was not "
        "found and has no default (write 'variables.missing|null' to allow a missing value)."
    ]
    assert result_node(result) == "error_node"


@pytest.mark.asyncio
async def test_batch_run_failure_names_the_row_range(monkeypatch):
    monkeypatch.setattr(
        RunPythonCodeService, "run_code", fake_run_code_error, raising=True
    )
    groups = [
        ClassificationConditionGroupData(
            group_name="first", expression="False", next_node="wrong", order=0
        ),
        ClassificationConditionGroupData(
            group_name="second", expression="False", next_node="wrong", order=1
        ),
        ClassificationConditionGroupData(
            group_name="last", expression="True", next_node="wrong", order=2
        ),
    ]
    subgraph, redis_service = build_subgraph_with_redis(
        make_node_data(condition_groups=groups, next_error_node="error_node")
    )

    result = await subgraph.ainvoke(make_state())

    assert (
        result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "error_node"
    )
    error_message = next(
        message
        for message in published_messages(redis_service)
        if message["message_type"] == "error"
    )
    assert error_message["error"]["detail"] == 'Conditions "first" to "last": boom'


# ---------------------------------------------------------------------------
# Exception text sanitization
# ---------------------------------------------------------------------------


_SENSITIVE_EXCEPTION_TEXT = "sk-live-abcdef at https://internal-llm.epicstaff.local:8443"


def first_error_message(redis_service: MagicMock) -> dict:
    return next(
        message
        for message in published_messages(redis_service)
        if message["message_type"] == "error"
    )


def litellm_authentication_error(message: str) -> Exception:
    return litellm.AuthenticationError(message=message, llm_provider="openai", model="gpt-4o")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raised", "expected_code", "expected_details"),
    [
        (
            lambda: litellm_authentication_error(_SENSITIVE_EXCEPTION_TEXT),
            "llm_auth",
            'Prompt "classify": The provider rejected the API key for model "gpt-4o".',
        ),
        (
            lambda: litellm.RateLimitError(
                message=_SENSITIVE_EXCEPTION_TEXT, llm_provider="openai", model="gpt-4o"
            ),
            "llm_rate_limit",
            'Prompt "classify": The provider\'s rate limit for model "gpt-4o" was reached.',
        ),
        # Not a litellm error, e.g. a bug or a parse failure: not reported as an LLM failure.
        (
            lambda: RuntimeError(_SENSITIVE_EXCEPTION_TEXT),
            "node_failed",
            'Node "cdt_node" failed.',
        ),
        (
            lambda: ValueError(f"Expecting value: {_SENSITIVE_EXCEPTION_TEXT}"),
            "node_failed",
            'Node "cdt_node" failed.',
        ),
    ],
    ids=["authentication-error", "rate-limit-error", "unknown-error", "parse-error"],
)
async def test_llm_failure_states_the_fact_after_the_prompt_and_logs_the_provider_text(
    monkeypatch, captured_logs, raised, expected_code, expected_details
):
    """The provider's own message can quote the API key and endpoint: it stays in the log."""
    monkeypatch.setattr(RunPythonCodeService, "run_code", fake_run_code, raising=True)
    prompt_config = PromptConfigData(
        prompt_text="Classify {text}",
        llm_data=LLMData(provider="openai", config=LLMConfigData(model="gpt-4o")),
        result_variable="classification_result",
    )
    groups = [
        ClassificationConditionGroupData(
            group_name="prompt_row",
            expression="True",
            prompt_id="classify",
            next_node="after_prompt",
            order=0,
        ),
    ]
    subgraph, redis_service = build_subgraph_with_redis(
        make_node_data(
            condition_groups=groups,
            prompts={"classify": prompt_config},
            next_error_node="error_node",
        )
    )

    with patch("litellm.acompletion", new_callable=AsyncMock) as mock_completion:
        mock_completion.side_effect = raised()
        result = await subgraph.ainvoke(make_state({"text": "hello"}))

    assert result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "error_node"
    error = first_error_message(redis_service)["error"]
    assert (error["code"], error["detail"]) == (expected_code, expected_details)
    assert any("sk-live-abcdef" in record for record in captured_logs)
    # Only a litellm error is logged as a failed LLM call.
    llm_call_logged = any("LLM call failed" in record for record in captured_logs)
    assert llm_call_logged == expected_details.startswith("Prompt ")


# ---------------------------------------------------------------------------
# System One entries
# ---------------------------------------------------------------------------


class FakeSystemOneAdapter:
    """Answers every question with a fixed noul and records the state it got."""

    def __init__(self, noul: float = 0.92, error: Exception | None = None, cost: float = 0.0):
        self.noul, self.error, self.cost, self.states = noul, error, cost, []

    async def evaluate(self, *, config, state, questions, **_spend_scope):
        self.states.append(state)
        if self.error:
            raise self.error
        answers = {name: NoulAnswer(type="noul", noul=self.noul) for name in questions}
        result = SystemOneResult(answers=answers, provider=config.provider, model_version="fake-1")
        return result, TokenUsage(prompt_tokens=7, total_tokens=7, total_cost_usd=self.cost)


FAKE_CONFIG = SystemOneConfigData(id=1, provider="fake")


def system_one_node(
    config: SystemOneConfigData | None = FAKE_CONFIG,
    questions: dict | None = None,
    input_map: dict | None = None,
):
    entry = PromptConfigData(
        prompt_text="",
        kind="system_one",
        system_one_config=config,
        questions=(
            {"is_engineering": {"type": "noul", "instructions": "Engineering?"}}
            if questions is None
            else questions
        ),
        input_map={"company": "variables.company"} if input_map is None else input_map,
        result_variable="company_check",
    )
    rows = [
        row(0, prompt_id="company_check", continue_flag=True),
        row(1, "company_check.answers.is_engineering.noul > 0.8", "eng_branch"),
    ]
    return make_node_data(
        condition_groups=rows,
        prompts={"company_check": entry},
        default_next_node="other",
        next_error_node="error_node",
    )


def result_node(result) -> str:
    return result["system_variables"]["nodes"]["cdt_node"]["result_node"]


@pytest.fixture
def sandbox(monkeypatch):
    monkeypatch.setattr(RunPythonCodeService, "run_code", fake_run_code, raising=True)


@pytest.mark.asyncio
async def test_a_system_one_row_stores_answers_and_the_next_row_routes_on_them(
    monkeypatch, sandbox
):
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "fake", FakeSystemOneAdapter(noul=0.92))
    subgraph, _ = build_subgraph_with_redis(system_one_node())

    result = await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert result_node(result) == "eng_branch"
    assert result["variables"]["company_check"]["answers"]["is_engineering"]["noul"] == 0.92


@pytest.mark.asyncio
async def test_below_threshold_takes_the_default_path(monkeypatch, sandbox):
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "fake", FakeSystemOneAdapter(noul=0.5))
    subgraph, _ = build_subgraph_with_redis(system_one_node())

    result = await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert result_node(result) == "other"
    assert result["variables"]["company_check"]["answers"]["is_engineering"]["noul"] == 0.5


TYPESAFE_RECORDED = (
    '{"model":"jev-1.14.0","answers":{"is_engineering":{"type":"noul","noul":0.93},'
    '"department":{"type":"choice","choice":"engineering","confidence":1.0,'
    '"probabilities":{"engineering":1.0,"sales":0.0}},'
    '"size":{"type":"score","score":0.48,"confidence":0.26,'
    '"legend":{"0":"small","1":"medium","2":"large"},'
    '"probabilities":{"0":0.53,"1":0.45,"2":0.02}}},'
    '"usage":{"input_tokens":377,"output_tokens":64}}'
)
OPENAI_RECORDED = (
    '{"model":"gpt-6-luna","answers":[{"type":"predicate","name":"is_engineering",'
    '"probability":0.95},{"type":"choice","name":"department","choice":"engineering",'
    '"probabilities":[{"value":"engineering","probability":0.97},'
    '{"value":"sales","probability":0.03}],"confidence":0.94},'
    '{"type":"score","name":"size","score":1.0,"probabilities":['
    '{"value":0,"label":"small","probability":0.0},{"value":1,"label":"medium",'
    '"probability":1.0},{"value":2,"label":"large","probability":0.0}],"confidence":1.0}],'
    '"usage":{"input_tokens":420,"output_tokens":0}}'
)
LLM_MODEL = "gpt-4o-mini"


# The api keys arrive sealed with the transport key, the way django_app sends them.
def real_typesafe_config() -> SystemOneConfigData:
    return SystemOneConfigData(
        id=1,
        provider="typesafe",
        model_name="jev-1.14.0",
        api_key=TEST_SECRETS_CRYPTOGRAPHER.encrypt("ts-key"),
    )


def real_openai_config() -> SystemOneConfigData:
    return SystemOneConfigData(
        id=3,
        provider="openai",
        model_name="gpt-6-luna",
        api_key=TEST_SECRETS_CRYPTOGRAPHER.encrypt("sk-key"),
    )


def llm_system_one_reply() -> ModelResponse:
    """An LLM reply that answers the System One question `is_engineering` with 0.92."""
    return ModelResponse(
        model=LLM_MODEL,
        choices=[
            {
                "message": {
                    "role": "assistant",
                    "content": json.dumps({"answers": {"is_engineering": {"noul": 0.92}}}),
                }
            }
        ],
        usage=Usage(prompt_tokens=50, completion_tokens=20, total_tokens=70),
    )


def real_llm_config() -> SystemOneConfigData:
    return SystemOneConfigData(
        id=2,
        provider="llm",
        llm_data=LLMData(provider="openai", config=LLMConfigData(model=LLM_MODEL)),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("config", "expected_provider", "expected_model_version"),
    [
        pytest.param(real_typesafe_config(), "typesafe", "jev-1.14.0", id="typesafe"),
        pytest.param(real_llm_config(), "llm", LLM_MODEL, id="llm"),
        pytest.param(real_openai_config(), "openai", "gpt-6-luna", id="openai"),
    ],
)
async def test_switching_the_provider_needs_no_table_change(
    monkeypatch, sandbox, config, expected_provider, expected_model_version
):
    typesafe = TypeSafeAdapter(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=TYPESAFE_RECORDED)
        )
    )
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "typesafe", typesafe)
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "llm", LlmSystemOneAdapter())
    openai = OpenAIDecisionsAdapter(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=OPENAI_RECORDED))
    )
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "openai", openai)
    subgraph, redis_service = build_subgraph_with_redis(system_one_node(config))

    with patch("litellm.acompletion", new_callable=AsyncMock, return_value=llm_system_one_reply()):
        result = await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert result_node(result) == "eng_branch"
    message = next(
        m for m in published_messages(redis_service) if m["message_type"] == "classification_prompt"
    )
    assert message["provider"] == expected_provider
    assert message["model_version"] == expected_model_version


@pytest.mark.asyncio
async def test_a_new_provider_runs_through_the_cdt_with_one_registry_entry(monkeypatch, sandbox):
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "fake", FakeSystemOneAdapter(noul=0.99))
    subgraph, _ = build_subgraph_with_redis(system_one_node())

    result = await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert result_node(result) == "eng_branch"


@pytest.mark.asyncio
async def test_the_message_carries_provider_model_version_state_and_raw_result(
    monkeypatch, sandbox
):
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "fake", FakeSystemOneAdapter(cost=0.0000158))
    subgraph, redis_service = build_subgraph_with_redis(system_one_node())

    await subgraph.ainvoke(make_state({"company": "Acme"}))

    message = next(
        m for m in published_messages(redis_service) if m["message_type"] == "classification_prompt"
    )
    stored = {
        "answers": {"is_engineering": {"type": "noul", "noul": 0.92}},
        "provider": "fake",
        "model_version": "fake-1",
    }
    assert message["provider"] == "fake"
    assert message["model_version"] == "fake-1"
    assert message["prompt_text"] == json.dumps({"company": "Acme"}, indent=2)
    assert message["raw_response"] == json.dumps(stored)
    assert message["parsed_result"] == stored
    assert message["result_variable"] == "company_check"
    assert message["usage"]["total_cost_usd"] == 0.0000158


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("node_kwargs", "adapter_error", "expected"),
    [
        pytest.param(
            {"config": None},
            None,
            'Prompt "company_check" has no System One config.',
            id="no-config",
        ),
        pytest.param(
            {"questions": {}},
            None,
            'Prompt "company_check" has no valid System One questions.',
            id="no-questions",
        ),
        pytest.param(
            {"questions": {"1bad": {"type": "noul", "instructions": "x"}}},
            None,
            'Prompt "company_check" has no valid System One questions.',
            id="invalid-question-name",
        ),
        pytest.param(
            {"input_map": {}},
            None,
            'Prompt "company_check" has no input values.',
            id="empty-input-map",
        ),
        pytest.param(
            {"input_map": {"company": "variables.missing|null"}},
            None,
            'Prompt "company_check" has no input values.',
            id="every-input-value-is-none",
        ),
        pytest.param(
            {"input_map": {"company": "variables.missing"}},
            None,
            "Prompt 'company_check' input map entry 'company': "
            "variable path 'variables.missing' was not found and has no default "
            "(write 'variables.missing|null' to allow a missing value).",
            id="missing-path-without-default",
        ),
        pytest.param(
            {},
            SystemOneError("TypeSafe rate limit reached."),
            'Prompt "company_check": TypeSafe rate limit reached.',
            id="adapter-reports-a-system-one-error",
        ),
        pytest.param(
            {},
            RuntimeError("401 key=ts-secret"),
            "Prompt \"company_check\": System One provider 'fake' failed.",
            id="adapter-crashes-with-provider-text",
        ),
    ],
)
async def test_a_failing_system_one_entry_takes_the_error_path_with_our_own_message(
    monkeypatch, sandbox, node_kwargs, adapter_error, expected
):
    adapter = FakeSystemOneAdapter(error=adapter_error)
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "fake", adapter)
    subgraph, redis_service = build_subgraph_with_redis(system_one_node(**node_kwargs))

    result = await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert result_node(result) == "error_node"
    details = first_error_message(redis_service)["error"]["detail"]
    assert details == expected
    assert "ts-secret" not in details
    if adapter_error is None:
        assert adapter.states == []


@pytest.mark.asyncio
async def test_system_one_input_map_sends_the_default_of_a_missing_path(monkeypatch, sandbox):
    adapter = FakeSystemOneAdapter()
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "fake", adapter)
    node_data = system_one_node(
        input_map={"region": "variables.region|null", "company": "variables.company"}
    )
    subgraph, _ = build_subgraph_with_redis(node_data)

    result = await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert adapter.states == [{"region": None, "company": "Acme"}]
    assert result_node(result) == "eng_branch"


@pytest.mark.asyncio
async def test_llm_entries_are_unchanged(sandbox):
    prompt_config = PromptConfigData(
        prompt_text="Classify {text}",
        llm_data=make_llm_data(),
        result_variable="classification_result",
    )
    groups = [row(0, "True", "after_prompt", prompt_id="classify")]
    subgraph, redis_service = build_subgraph_with_redis(
        make_node_data(condition_groups=groups, prompts={"classify": prompt_config})
    )
    completion = MagicMock()
    completion.choices = [MagicMock()]
    completion.choices[0].message.content = '{"label": "a"}'
    completion.usage.prompt_tokens = completion.usage.completion_tokens = 1
    completion.usage.total_tokens = 2

    with patch("litellm.acompletion", new_callable=AsyncMock, return_value=completion):
        result = await subgraph.ainvoke(make_state({"text": "hello"}))

    assert result_node(result) == "after_prompt"
    message = next(
        m for m in published_messages(redis_service) if m["message_type"] == "classification_prompt"
    )
    assert message["provider"] is None
    assert message["model_version"] is None
    assert message["prompt_text"] == "Classify hello"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "node_data_overrides",
    [
        pytest.param(
            {"pre_python_code": _FAILING_CODE, "pre_output_variable_path": "variables.__class__.status"},
            id="pre-computation",
        ),
        pytest.param(
            {"post_python_code": _FAILING_CODE, "post_output_variable_path": "variables.__class__.status"},
            id="post-computation",
        ),
    ],
)
async def test_underscore_computation_output_path_routes_to_error_without_a_sandbox_call(
    monkeypatch, node_data_overrides
):
    calls = record_run_code(monkeypatch)
    node_data = make_node_data(next_error_node="error_node").model_copy(update=node_data_overrides)
    subgraph, redis_service = build_subgraph_with_redis(node_data)

    result = await subgraph.ainvoke(make_state())

    assert calls == []
    error_details = [
        message["error"]["detail"]
        for message in published_messages(redis_service)
        if message["message_type"] == "error"
    ]
    assert error_details == [
        "Variable path 'variables.__class__.status' is not allowed: path segments cannot start with '_'."
    ]
    assert result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "error_node"


async def run_prompt_and_capture(monkeypatch, prompt_text: str, variables: dict):
    """Run one prompt row; return the prompt sent to the LLM and the published messages."""
    monkeypatch.setattr(RunPythonCodeService, "run_code", fake_run_code, raising=True)
    prompt_config = PromptConfigData(
        prompt_text=prompt_text, llm_data=make_llm_data(), result_variable="classification_result"
    )
    groups = [
        ClassificationConditionGroupData(
            group_name="prompt_row",
            expression="True",
            prompt_id="classify",
            next_node="after_prompt",
            order=0,
        ),
    ]
    subgraph, redis_service = build_subgraph_with_redis(
        make_node_data(condition_groups=groups, prompts={"classify": prompt_config})
    )
    mock_response = MagicMock()
    mock_response.usage.total_tokens = 1
    mock_response.usage.prompt_tokens = 1
    mock_response.usage.completion_tokens = 0
    mock_response.choices = [MagicMock()]
    mock_response.choices[0].message.content = '{"label": "positive"}'

    with patch("litellm.acompletion", new_callable=AsyncMock) as mock_completion:
        mock_completion.return_value = mock_response
        await subgraph.ainvoke(make_state(variables))

    (llm_message,) = mock_completion.call_args.kwargs["messages"]
    return llm_message["content"], published_messages(redis_service)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prompt_text", "expected_prompt"),
    [
        ("Classify {text}", "Classify hello"),
        ("Classify {user}", "Classify {'name': 'Ann'}"),
        ("Classify {text} as {label}", "Classify {text} as {label}"),
        ('Classify {text}. Reply {{"label": "x"}}', 'Classify hello. Reply {"label": "x"}'),
        ('Classify {text}. Reply {"label": "x"}', 'Classify {text}. Reply {"label": "x"}'),
        ("Classify {user.name}", "Classify Ann"),
        ("Classify {context[user_input]}", "Classify hi"),
        ("Classify {text[0]}", "Classify {text[0]}"),
        ("Classify { brace {text}", "Classify { brace {text}"),
    ],
    ids=[
        "plain",
        "nested-value",
        "missing-variable-sends-prompt-as-written",
        "escaped-braces",
        "json-example-sends-prompt-as-written",
        "dotted-key-path",
        "key-path",
        "index-into-text-sends-prompt-as-written",
        "lone-brace-sends-prompt-as-written",
    ],
)
async def test_prompt_is_rendered_from_flow_variables(monkeypatch, prompt_text, expected_prompt):
    sent_prompt, messages = await run_prompt_and_capture(
        monkeypatch,
        prompt_text,
        {"text": "hello", "user": {"name": "Ann"}, "context": {"user_input": "hi"}},
    )

    assert sent_prompt == expected_prompt
    (prompt_message,) = [
        message for message in messages if message["message_type"] == "classification_prompt"
    ]
    assert prompt_message["prompt_text"] == expected_prompt


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "placeholder",
    [
        "{context.__class__}",
        "{context.update.__globals__[ast].sys.modules[os].environ[CDT_PROMPT_TEST_CANARY]}",
    ],
    ids=["dunder-attribute", "chain-into-the-environment"],
)
async def test_refused_prompt_placeholder_routes_to_the_error_node_without_an_llm_call(
    monkeypatch, placeholder
):
    canary_value = "canary-from-the-crew-environment"
    monkeypatch.setenv("CDT_PROMPT_TEST_CANARY", canary_value)
    monkeypatch.setattr(RunPythonCodeService, "run_code", fake_run_code, raising=True)
    prompt_config = PromptConfigData(
        prompt_text=f"Classify {placeholder}",
        llm_data=make_llm_data(),
        result_variable="classification_result",
    )
    groups = [
        ClassificationConditionGroupData(
            group_name="prompt_row",
            expression="True",
            prompt_id="classify",
            next_node="after_prompt",
            order=0,
        ),
    ]
    subgraph, redis_service = build_subgraph_with_redis(
        make_node_data(
            condition_groups=groups,
            prompts={"classify": prompt_config},
            next_error_node="error_node",
        )
    )

    with patch("litellm.acompletion", new_callable=AsyncMock) as mock_completion:
        result = await subgraph.ainvoke(make_state({"context": {"user_input": "hi"}}))

    mock_completion.assert_not_awaited()
    assert result["system_variables"]["nodes"]["cdt_node"]["result_node"] == "error_node"
    details = first_error_message(redis_service)["error"]["detail"]
    assert details.startswith('Prompt "classify": ')
    assert f"'{placeholder}'" in details
    assert canary_value not in json.dumps(published_messages(redis_service))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prompt_text", "expected_warnings"),
    [
        ("Classify {text}", []),
        (
            "Classify {0}",
            [
                "Classification node 'cdt_node' prompt sent as written, no placeholder filled: "
                "Placeholder '{0}' has no variable name, so it is never filled."
            ],
        ),
        (
            "Classify {text:>10}",
            [
                "Classification node 'cdt_node' prompt sent as written, no placeholder filled: "
                "Placeholder '{text:>10}' has a format spec or conversion, which is not "
                "supported. If it is example text, write its braces as '{{' and '}}'."
            ],
        ),
    ],
    ids=["rendered-no-warning", "positional-placeholder", "format-spec"],
)
async def test_prompt_sent_unrendered_leaves_a_warning(monkeypatch, prompt_text, expected_warnings):
    lines: list[str] = []
    sink_id = logger.add(lines.append, level="WARNING", format="{message}")
    try:
        await run_prompt_and_capture(monkeypatch, prompt_text, {"text": "hello", "user": {"name": "Ann"}})
    finally:
        logger.remove(sink_id)

    assert [line.strip() for line in lines if "prompt sent as written" in line] == expected_warnings


# ---------------------------------------------------------------------------
# Facts the node states itself
# ---------------------------------------------------------------------------


@pytest.fixture
def captured_logs():
    records: list[str] = []
    sink_id = logger.add(records.append, level="WARNING")
    yield records
    logger.remove(sink_id)


def _one_row_node(**row_fields) -> ClassificationDecisionTableNodeData:
    return make_node_data(
        condition_groups=[
            ClassificationConditionGroupData(
                group_name="High score", next_node="after", order=0, **row_fields
            )
        ],
        next_error_node="error_node",
    )


@pytest.mark.asyncio
async def test_failing_manipulation_run_keeps_the_sandbox_text_after_the_condition(monkeypatch):
    async def expression_ok_then_manipulation_fails(
        self, python_code_data, inputs, stop_event=None, additional_global_kwargs=None,
        storage_credentials=None,
    ):
        if "expressions" in inputs:
            return await fake_run_code(self, python_code_data, inputs, stop_event)
        return await fake_run_code_error(self, python_code_data, inputs, stop_event)

    monkeypatch.setattr(RunPythonCodeService, "run_code", expression_ok_then_manipulation_fails)
    subgraph, redis_service = build_subgraph_with_redis(
        _one_row_node(expression="True", manipulation="variables.total = 1")
    )

    await subgraph.ainvoke(make_state())

    assert first_error_message(redis_service)["error"]["detail"] == 'Condition "High score": boom'


@pytest.mark.asyncio
async def test_unreadable_expression_result_states_a_server_error_and_logs_the_data(
    monkeypatch, captured_logs
):
    async def unreadable_result(
        self, python_code_data, inputs, stop_event=None, additional_global_kwargs=None,
        storage_credentials=None,
    ):
        return {
            "returncode": 0,
            "result_data": "<html>proxy at internal-host</html>",
            "stderr": "",
            "execution_id": "test",
        }

    monkeypatch.setattr(RunPythonCodeService, "run_code", unreadable_result)
    subgraph, redis_service = build_subgraph_with_redis(_one_row_node(expression="True"))

    await subgraph.ainvoke(make_state())

    assert first_error_message(redis_service)["error"]["detail"] == (
        "Condition \"High score\": The code couldn't run because of a server error."
    )
    assert any("internal-host" in record for record in captured_logs)


@pytest.mark.asyncio
async def test_prompt_without_an_llm_states_it(monkeypatch):
    record_run_code(monkeypatch)
    node_data = make_node_data(
        condition_groups=[
            ClassificationConditionGroupData(
                group_name="High score", expression="True", prompt_id="classify",
                next_node="after", order=0,
            )
        ],
        prompts={"classify": PromptConfigData(prompt_text="Classify", llm_data=None, llm_id=5)},
        next_error_node="error_node",
    )
    subgraph, redis_service = build_subgraph_with_redis(node_data)

    await subgraph.ainvoke(make_state())

    assert first_error_message(redis_service)["error"] == {
        "code": "classification_decision_table_failed",
        "detail": 'Prompt "classify" has no LLM.',
        "attr": None,
        "context": None,
    }


@pytest.mark.asyncio
async def test_unexpected_error_states_that_the_node_failed_and_logs_the_raw_error(
    monkeypatch, captured_logs
):
    async def crashing_run_code(
        self, python_code_data, inputs, stop_event=None, additional_global_kwargs=None,
        storage_credentials=None,
    ):
        raise KeyError("email at internal-host")

    monkeypatch.setattr(RunPythonCodeService, "run_code", crashing_run_code)
    subgraph, redis_service = build_subgraph_with_redis(_one_row_node(expression="True"))

    result = await subgraph.ainvoke(make_state())

    assert result_node(result) == "error_node"
    assert first_error_message(redis_service)["error"] == {
        "code": "node_failed",
        "detail": 'Node "cdt_node" failed.',
        "attr": None,
        "context": None,
    }
    assert any("internal-host" in record for record in captured_logs)


# ---------------------------------------------------------------------------
# Transport-sealed secrets: django_app seals every key it sends to crew, and the
# CDT decrypts the ones it sends to an LLM provider itself.
# ---------------------------------------------------------------------------

BROKEN_TOKEN = "gAAAAABroken-token"


def sealed(value: str) -> str:
    return TEST_SECRETS_CRYPTOGRAPHER.encrypt(value)


def recording_transport(reply_body: str, requests: list[httpx.Request]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, content=reply_body)

    return httpx.MockTransport(handle)


@pytest.mark.asyncio
async def test_prompt_llm_call_gets_the_decrypted_api_key_and_header_markers(monkeypatch):
    kwargs = await run_prompt_row_and_capture_acompletion_kwargs(
        monkeypatch,
        LLMConfigData(
            model="gpt-4o-mini",
            api_key=sealed("sk-plain"),
            extra_headers={
                "Authorization": f"Bearer epicstaff_secret({sealed('token')})",
                "X-Team": "core",
            },
        ),
    )

    assert kwargs["api_key"] == "sk-plain"
    assert kwargs["extra_headers"] == {"Authorization": "Bearer token", "X-Team": "core"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "adapter_class", "model_name", "reply_body"),
    [
        pytest.param("typesafe", TypeSafeAdapter, "jev-1.14.0", TYPESAFE_RECORDED, id="typesafe"),
        pytest.param("openai", OpenAIDecisionsAdapter, "gpt-6-luna", OPENAI_RECORDED, id="openai"),
    ],
)
async def test_system_one_provider_request_carries_the_decrypted_api_key(
    monkeypatch, sandbox, provider, adapter_class, model_name, reply_body
):
    requests: list[httpx.Request] = []
    adapter = adapter_class(transport=recording_transport(reply_body, requests))
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, provider, adapter)
    config = SystemOneConfigData(
        id=1, provider=provider, model_name=model_name, api_key=sealed("provider-key")
    )
    subgraph, _ = build_subgraph_with_redis(system_one_node(config))

    result = await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert result_node(result) == "eng_branch"
    assert [request.headers["Authorization"] for request in requests] == ["Bearer provider-key"]


@pytest.mark.asyncio
async def test_system_one_llm_call_gets_the_decrypted_api_key(monkeypatch, sandbox):
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "llm", LlmSystemOneAdapter())
    config = SystemOneConfigData(
        id=2,
        provider="llm",
        llm_data=LLMData(
            provider="openai", config=LLMConfigData(model=LLM_MODEL, api_key=sealed("llm-key"))
        ),
    )
    subgraph, _ = build_subgraph_with_redis(system_one_node(config))

    with patch(
        "litellm.acompletion", new_callable=AsyncMock, return_value=llm_system_one_reply()
    ) as mock_completion:
        result = await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert result_node(result) == "eng_branch"
    assert mock_completion.call_args.kwargs["api_key"] == "llm-key"


@pytest.mark.asyncio
async def test_undecryptable_prompt_key_routes_to_the_error_node_without_an_llm_call(
    monkeypatch,
):
    monkeypatch.setattr(RunPythonCodeService, "run_code", fake_run_code, raising=True)
    prompt_config = PromptConfigData(
        prompt_text="Classify {text}",
        llm_data=LLMData(
            provider="openai", config=LLMConfigData(model="gpt-4o-mini", api_key=BROKEN_TOKEN)
        ),
        result_variable="classification_result",
    )
    groups = [row(0, "True", "after_prompt", prompt_id="classify")]
    subgraph, redis_service = build_subgraph_with_redis(
        make_node_data(
            condition_groups=groups,
            prompts={"classify": prompt_config},
            next_error_node="error_node",
        )
    )

    with patch("litellm.acompletion", new_callable=AsyncMock) as mock_completion:
        result = await subgraph.ainvoke(make_state({"text": "hello"}))

    assert result_node(result) == "error_node"
    assert mock_completion.await_count == 0
    assert first_error_message(redis_service)["error"]["detail"] == (
        'Prompt "classify": api_key could not be decrypted.'
    )
    assert BROKEN_TOKEN not in json.dumps(published_messages(redis_service))


@pytest.mark.asyncio
async def test_undecryptable_system_one_key_routes_to_the_error_node_without_a_provider_call(
    monkeypatch, sandbox
):
    adapter = FakeSystemOneAdapter()
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "fake", adapter)
    config = SystemOneConfigData(id=1, provider="fake", api_key=BROKEN_TOKEN)
    subgraph, redis_service = build_subgraph_with_redis(system_one_node(config))

    result = await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert result_node(result) == "error_node"
    assert adapter.states == []
    assert first_error_message(redis_service)["error"]["detail"] == (
        'Prompt "company_check": api_key could not be decrypted.'
    )
    assert BROKEN_TOKEN not in json.dumps(published_messages(redis_service))


_SANDBOX_LOST_DETAIL = "Sandbox worker was lost; the job may not have finished."


async def fake_run_code_sandbox_lost(
    self,
    python_code_data,
    inputs,
    stop_event=None,
    additional_global_kwargs=None,
    storage_credentials=None,
):
    return {
        "returncode": 1,
        "result_data": None,
        "stderr": "",
        "error": {"code": "worker_lost", "detail": _SANDBOX_LOST_DETAIL},
        "execution_id": "test",
    }


async def _expressions_ok_then_sandbox_lost(
    self, python_code_data, inputs, stop_event=None, additional_global_kwargs=None,
    storage_credentials=None,
):
    if "expressions" in inputs:
        return await fake_run_code(self, python_code_data, inputs, stop_event)
    return await fake_run_code_sandbox_lost(self, python_code_data, inputs, stop_event)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("run_code", "node_data", "expected_details"),
    [
        pytest.param(
            fake_run_code_sandbox_lost,
            make_node_data(next_error_node="error_node").model_copy(
                update={"pre_python_code": _FAILING_CODE}
            ),
            f"Pre-computation code: {_SANDBOX_LOST_DETAIL}",
            id="computation-code",
        ),
        pytest.param(
            fake_run_code_sandbox_lost,
            make_node_data(
                condition_groups=[
                    ClassificationConditionGroupData(
                        group_name="first", expression="False", next_node="wrong", order=0
                    ),
                    ClassificationConditionGroupData(
                        group_name="last", expression="True", next_node="wrong", order=1
                    ),
                ],
                next_error_node="error_node",
            ),
            f'Conditions "first" to "last": {_SANDBOX_LOST_DETAIL}',
            id="condition-batch",
        ),
        pytest.param(
            _expressions_ok_then_sandbox_lost,
            _one_row_node(expression="True", manipulation="variables.total = 1"),
            f'Condition "High score": {_SANDBOX_LOST_DETAIL}',
            id="manipulation",
        ),
    ],
)
async def test_a_sandbox_failure_streams_its_code_and_detail_after_what_it_ran(
    monkeypatch, run_code, node_data, expected_details
):
    monkeypatch.setattr(RunPythonCodeService, "run_code", run_code, raising=True)
    subgraph, redis_service = build_subgraph_with_redis(node_data)

    await subgraph.ainvoke(make_state())

    error = first_error_message(redis_service)["error"]
    assert (error["code"], error["detail"]) == ("worker_lost", expected_details)


def _run_code_failing_with(stderr: str, error: dict):
    async def run_code(
        self,
        python_code_data,
        inputs,
        stop_event=None,
        additional_global_kwargs=None,
        storage_credentials=None,
    ):
        return {
            "returncode": 1,
            "result_data": None,
            "stderr": stderr,
            "error": error,
            "execution_id": "test",
        }

    return run_code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stderr", "error", "expected_card"),
    [
        pytest.param(
            "child wrote this",
            {"code": "result_too_large", "detail": "The function's return value is too big to save."},
            (
                "result_too_large",
                "Pre-computation code: The function's return value is too big to save.",
            ),
            id="code-wrote-then-sandbox-failed",
        ),
        pytest.param(
            "",
            {"code": "worker_lost", "detail": _SANDBOX_LOST_DETAIL, "attr": None},
            ("worker_lost", f"Pre-computation code: {_SANDBOX_LOST_DETAIL}"),
            id="error-with-an-extra-field",
        ),
        pytest.param(
            "",
            {"code": "worker_lost", "reason": "/opt/sandbox/worker.py line 3"},
            (
                "server_error",
                "Pre-computation code: The code couldn't run because of a server error.",
            ),
            id="malformed-error",
        ),
    ],
)
async def test_computation_code_the_sandbox_failed_shows_the_sandbox_failure_not_the_stderr(
    monkeypatch, stderr, error, expected_card
):
    monkeypatch.setattr(
        RunPythonCodeService, "run_code", _run_code_failing_with(stderr, error), raising=True
    )
    node_data = make_node_data(next_error_node="error_node").model_copy(
        update={"pre_python_code": _FAILING_CODE}
    )
    subgraph, redis_service = build_subgraph_with_redis(node_data)

    await subgraph.ainvoke(make_state())

    error = first_error_message(redis_service)["error"]
    assert (error["code"], error["detail"]) == expected_card


# ---------------------------------------------------------------------------
# Node-level fallback LLM: retried once when a prompt's own config hits a
# provider-side error.
# ---------------------------------------------------------------------------

PRIMARY_RECORD = {"id": 1, "config_name": "Primary", "model": "gpt-primary"}
FALLBACK_RECORD = {"id": 2, "config_name": "Backup", "model": "gpt-fallback"}
DROPPED_FALLBACK_WARNING = (
    'Fallback LLM config "Backup" is unavailable (SecretResolutionError) and was skipped.'
)


def provider_error(error_class: type[Exception]) -> Exception:
    return error_class(message=_SENSITIVE_EXCEPTION_TEXT, llm_provider="openai", model="gpt")


def llm_reply(content: dict, prompt_tokens: int, completion_tokens: int) -> ModelResponse:
    return ModelResponse(
        choices=[{"message": {"role": "assistant", "content": json.dumps(content)}}],
        usage=Usage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


def fake_provider(errors_by_model: dict[str, Exception]):
    """A litellm.acompletion that fails for the models in `errors_by_model` and records each call."""
    calls: list[dict] = []

    async def acompletion(**kwargs):
        calls.append(kwargs)
        for model, error in errors_by_model.items():
            if kwargs["model"].endswith(model):
                raise error
        return llm_reply({"label": "positive"}, prompt_tokens=7, completion_tokens=3)

    return acompletion, calls


def fallback_node(
    *,
    prompt_llm_id: int = 1,
    fallback_llm: LLMData | None = None,
    fallback_llm_config_id: int | None = 2,
    fallback_llm_warning: str | None = None,
) -> ClassificationDecisionTableNodeData:
    prompt_config = PromptConfigData(
        prompt_text="Classify {text}",
        llm_id=prompt_llm_id,
        llm_data=LLMData(
            provider="openai",
            config=LLMConfigData(
                model="gpt-primary", custom_name="Primary", api_key=sealed("primary-key")
            ),
        ),
        result_variable="classification_result",
    )
    node_data = make_node_data(
        condition_groups=[row(0, "True", "after_prompt", prompt_id="classify")],
        prompts={"classify": prompt_config},
        next_error_node="error_node",
    )
    node_data.fallback_llm_config_id = fallback_llm_config_id
    node_data.fallback_llm = fallback_llm
    node_data.fallback_llm_warning = fallback_llm_warning
    return node_data


def backup_llm(api_key: str | None = None) -> LLMData:
    return LLMData(
        provider="openai",
        config=LLMConfigData(
            model="gpt-fallback",
            custom_name="Backup",
            api_key=api_key or sealed("fallback-key"),
            input_cost_per_token=0.001,
            output_cost_per_token=0.002,
        ),
    )


def prompt_message(redis_service: MagicMock) -> dict:
    return next(
        message
        for message in published_messages(redis_service)
        if message["message_type"] == "classification_prompt"
    )


@pytest.mark.asyncio
async def test_provider_error_on_the_primary_is_answered_by_the_fallback(monkeypatch, sandbox):
    acompletion, calls = fake_provider({"gpt-primary": provider_error(litellm.RateLimitError)})
    subgraph, redis_service = build_subgraph_with_redis(fallback_node(fallback_llm=backup_llm()))

    with patch("litellm.acompletion", side_effect=acompletion):
        result = await subgraph.ainvoke(make_state({"text": "hello"}))

    assert result_node(result) == "after_prompt"
    assert result["variables"]["classification_result"] == {"label": "positive"}
    assert [call["api_key"] for call in calls] == ["primary-key", "fallback-key"]
    message = prompt_message(redis_service)
    assert message["llm_config"] == FALLBACK_RECORD
    assert message["fallback"] == {"primary": PRIMARY_RECORD, "error_type": "RateLimitError"}
    assert message["fallback_warning"] is None
    assert message["provider"] is None
    assert message["usage"]["total_tokens"] == 10
    assert message["usage"]["successful_requests"] == 1
    assert message["usage"]["total_cost_usd"] == pytest.approx(7 * 0.001 + 3 * 0.002)


_PRIMARY_RATE_LIMITED = (
    'Prompt "classify": The provider\'s rate limit for model "gpt-primary" was reached.'
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("node_kwargs", "primary_error", "expected_card"),
    [
        pytest.param(
            {"fallback_llm": backup_llm()},
            provider_error(litellm.BadRequestError),
            ("llm_failed", 'Prompt "classify": The LLM request for model "gpt-primary" failed.'),
            id="request-error-does-not-switch",
        ),
        pytest.param(
            {"fallback_llm": backup_llm(), "fallback_llm_config_id": 1},
            provider_error(litellm.RateLimitError),
            ("llm_rate_limit", _PRIMARY_RATE_LIMITED),
            id="fallback-is-the-prompt-config",
        ),
        pytest.param(
            {"fallback_llm": None, "fallback_llm_config_id": None},
            provider_error(litellm.RateLimitError),
            ("llm_rate_limit", _PRIMARY_RATE_LIMITED),
            id="no-fallback-configured",
        ),
        pytest.param(
            {"fallback_llm": None, "fallback_llm_warning": DROPPED_FALLBACK_WARNING},
            provider_error(litellm.RateLimitError),
            ("llm_rate_limit", f"{_PRIMARY_RATE_LIMITED} {DROPPED_FALLBACK_WARNING}"),
            id="fallback-dropped-at-session-build",
        ),
    ],
)
async def test_primary_failure_without_a_usable_fallback_takes_the_error_branch_after_one_call(
    monkeypatch, sandbox, node_kwargs, primary_error, expected_card
):
    acompletion, calls = fake_provider({"gpt-primary": primary_error})
    subgraph, redis_service = build_subgraph_with_redis(fallback_node(**node_kwargs))

    with patch("litellm.acompletion", side_effect=acompletion):
        result = await subgraph.ainvoke(make_state({"text": "hello"}))

    assert result_node(result) == "error_node"
    assert len(calls) == 1
    error = first_error_message(redis_service)["error"]
    assert (error["code"], error["detail"]) == expected_card
    assert _SENSITIVE_EXCEPTION_TEXT not in json.dumps(published_messages(redis_service))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fallback_llm", "errors_by_model", "expected_card"),
    [
        pytest.param(
            backup_llm(),
            {
                "gpt-primary": provider_error(litellm.RateLimitError),
                "gpt-fallback": provider_error(litellm.APIConnectionError),
            },
            (
                "llm_unavailable",
                'Prompt "classify": The provider of model "gpt-fallback" isn\'t responding.',
            ),
            id="fallback-call-fails",
        ),
        pytest.param(
            backup_llm(api_key=BROKEN_TOKEN),
            {"gpt-primary": provider_error(litellm.RateLimitError)},
            (
                "classification_decision_table_failed",
                'Prompt "classify": api_key could not be decrypted.',
            ),
            id="fallback-key-does-not-decrypt",
        ),
        pytest.param(
            backup_llm(),
            {
                "gpt-primary": provider_error(litellm.RateLimitError),
                "gpt-fallback": RuntimeError(_SENSITIVE_EXCEPTION_TEXT),
            },
            ("node_failed", 'Node "cdt_node" failed.'),
            id="fallback-fails-without-an-llm-error",
        ),
    ],
)
async def test_both_configs_failing_states_the_fallback_failure_without_provider_text(
    monkeypatch, sandbox, fallback_llm, errors_by_model, expected_card
):
    acompletion, _ = fake_provider(errors_by_model)
    subgraph, redis_service = build_subgraph_with_redis(fallback_node(fallback_llm=fallback_llm))

    with patch("litellm.acompletion", side_effect=acompletion):
        result = await subgraph.ainvoke(make_state({"text": "hello"}))

    assert result_node(result) == "error_node"
    error = first_error_message(redis_service)["error"]
    assert (error["code"], error["detail"]) == expected_card
    published = json.dumps(published_messages(redis_service))
    assert _SENSITIVE_EXCEPTION_TEXT not in published
    assert BROKEN_TOKEN not in published


@pytest.mark.asyncio
async def test_prompt_without_an_organisation_is_refused_once_the_session_used_its_token_budget(
    monkeypatch,
):
    monkeypatch.setattr(RunPythonCodeService, "run_code", fake_run_code, raising=True)
    redis = FakeAsyncRedis(decode_responses=True)
    await redis.hset(session_token_usage_key(1), mapping={"total_tokens": 1000})
    redis_service = recording_redis_service()
    redis_service.aioredis_client = redis
    prompt_config = PromptConfigData(
        prompt_text="Classify the following: {text}",
        llm_data=make_llm_data(),
        output_schema={"type": "object", "properties": {"label": {"type": "string"}}},
        result_variable="classification_result",
    )
    groups = [
        ClassificationConditionGroupData(
            group_name="prompt_row",
            expression="True",
            prompt_id="classify",
            next_node="after_prompt",
            continue_flag=False,
            order=0,
        ),
    ]
    subgraph = ClassificationDecisionTableNodeSubgraph(
        session_id=1,
        node_data=make_node_data(condition_groups=groups, prompts={"classify": prompt_config}),
        graph_builder=StateGraph(State),
        stop_event=StopEvent(),
        secrets_cryptographer=TEST_SECRETS_CRYPTOGRAPHER,
        redis_service=redis_service,
        org_id=None,
        token_budget=1000,
    ).build()

    with patch("litellm.acompletion", new_callable=AsyncMock) as completion:
        with pytest.raises(TokenBudgetReached):
            await subgraph.ainvoke(make_state({"text": "hello world"}))

    completion.assert_not_awaited()
    # A refusal stops the session; it is not this node's error.
    assert "error" not in [message["message_type"] for message in published_messages(redis_service)]


# ---------------------------------------------------------------------------
# System One spend: every provider is checked before its call and recorded after it
# ---------------------------------------------------------------------------

SPEND_ORG_ID = 7

# Cost of one call per provider: the LLM at its config prices (50 * 0.001 + 20 * 0.002),
# TypeSafe and OpenAI at their input price per token (377 * 0.042e-6, 420 * 0.10e-6).
SYSTEM_ONE_CALL_COSTS = {"llm": 0.09, "typesafe": 0.000015834, "openai": 0.000042}


def install_system_one_provider(monkeypatch, provider: str) -> tuple[SystemOneConfigData, list]:
    """Register the real adapter for `provider` behind a fake provider; return its config
    and the list every provider call lands in."""
    provider_calls: list = []
    if provider == "llm":

        async def fake_acompletion(**kwargs):
            provider_calls.append(kwargs)
            return llm_system_one_reply()

        monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
        monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "llm", LlmSystemOneAdapter())
        llm_config = LLMConfigData(
            model=LLM_MODEL, input_cost_per_token=0.001, output_cost_per_token=0.002
        )
        config = SystemOneConfigData(
            id=2, provider="llm", llm_data=LLMData(provider="openai", config=llm_config)
        )
        return config, provider_calls

    adapter_class, model_name, reply_body = {
        "typesafe": (TypeSafeAdapter, "jev-1.14.0", TYPESAFE_RECORDED),
        "openai": (OpenAIDecisionsAdapter, "gpt-6-luna", OPENAI_RECORDED),
    }[provider]
    adapter = adapter_class(transport=recording_transport(reply_body, provider_calls))
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, provider, adapter)
    config = SystemOneConfigData(
        id=1, provider=provider, model_name=model_name, api_key=sealed("provider-key")
    )
    return config, provider_calls


def build_spend_scoped_subgraph(node_data, redis, token_budget: int | None = None):
    redis_service = recording_redis_service()
    redis_service.aioredis_client = redis
    subgraph = ClassificationDecisionTableNodeSubgraph(
        session_id=1,
        node_data=node_data,
        graph_builder=StateGraph(State),
        stop_event=StopEvent(),
        secrets_cryptographer=TEST_SECRETS_CRYPTOGRAPHER,
        redis_service=redis_service,
        org_id=SPEND_ORG_ID,
        token_budget=token_budget,
    ).build()
    return subgraph, redis_service


async def org_at_its_day_limit(redis) -> None:
    await redis.hset(org_spend_limits_key(SPEND_ORG_ID), mapping={"day": "0.50"})
    await redis.set(org_spend_period_key(SPEND_ORG_ID, "day", datetime.now(UTC)), "0.50")


async def session_at_its_token_budget(redis) -> None:
    await redis.hset(session_token_usage_key(1), mapping={"total_tokens": 1000})


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["llm", "typesafe", "openai"])
@pytest.mark.parametrize(
    ("exhaust", "refusal"),
    [
        pytest.param(org_at_its_day_limit, SpendLimitReached, id="org-spend-limit"),
        pytest.param(session_at_its_token_budget, TokenBudgetReached, id="token-budget"),
    ],
)
async def test_system_one_prompt_is_refused_before_the_provider_call_once_spend_is_used(
    monkeypatch, sandbox, provider, exhaust, refusal
):
    config, provider_calls = install_system_one_provider(monkeypatch, provider)
    redis = FakeAsyncRedis(decode_responses=True)
    await exhaust(redis)
    subgraph, redis_service = build_spend_scoped_subgraph(
        system_one_node(config), redis, token_budget=1000
    )

    with pytest.raises(refusal):
        await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert provider_calls == []
    # A refusal stops the session; it is not this node's error.
    assert "error" not in [message["message_type"] for message in published_messages(redis_service)]


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["llm", "typesafe", "openai"])
async def test_system_one_prompt_cost_is_added_to_the_org_spend_as_classification(
    monkeypatch, sandbox, provider
):
    config, _ = install_system_one_provider(monkeypatch, provider)
    redis = FakeAsyncRedis(decode_responses=True)
    subgraph, _ = build_spend_scoped_subgraph(system_one_node(config), redis)

    result = await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert result_node(result) == "eng_branch"
    now = datetime.now(UTC)
    expected_cost = SYSTEM_ONE_CALL_COSTS[provider]
    day_spend = await redis.get(org_spend_period_key(SPEND_ORG_ID, "day", now))
    by_source = await redis.hgetall(org_spend_by_source_key(SPEND_ORG_ID, now))
    assert float(day_spend or 0) == pytest.approx(expected_cost)
    assert float(by_source.get("classification", 0)) == pytest.approx(expected_cost)


@pytest.mark.asyncio
async def test_a_system_one_call_openai_declines_is_still_added_to_the_org_spend(
    monkeypatch, sandbox
):
    declined_reply = (
        '{"model":"gpt-6-luna","answers":[{"type":"refusal","name":"is_engineering"}],'
        '"usage":{"input_tokens":420,"output_tokens":0}}'
    )
    adapter = OpenAIDecisionsAdapter(transport=recording_transport(declined_reply, []))
    monkeypatch.setitem(SYSTEM_ONE_ADAPTERS, "openai", adapter)
    config = SystemOneConfigData(
        id=1, provider="openai", model_name="gpt-6-luna", api_key=sealed("provider-key")
    )
    redis = FakeAsyncRedis(decode_responses=True)
    subgraph, _ = build_spend_scoped_subgraph(system_one_node(config), redis)

    result = await subgraph.ainvoke(make_state({"company": "Acme"}))

    assert result_node(result) == "error_node"
    now = datetime.now(UTC)
    by_source = await redis.hgetall(org_spend_by_source_key(SPEND_ORG_ID, now))
    assert float(by_source.get("classification", 0)) == pytest.approx(0.000042)
