"""
The request a Classification Decision Table prompt sends to litellm, per provider.

Each test runs a one-row CDT whose row only runs a prompt (no expression, so no
sandbox call). Only litellm.acompletion is mocked; its kwargs are the contract.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from dotdict import DotDict
from langgraph.graph import StateGraph

from models.state import State
from services.graph.events import StopEvent

from src.crew.services.graph.subgraphs.classification_decision_table_node import (
    ClassificationDecisionTableNodeSubgraph,
)
from src.shared.models.ai_providers import LLMConfigData, LLMData
from src.shared.models.graph_nodes import (
    ClassificationConditionGroupData,
    ClassificationDecisionTableNodeData,
    PromptConfigData,
)
from tests.secrets_cryptographer import TEST_SECRETS_CRYPTOGRAPHER


OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {"label": {"type": "string"}},
    "required": ["label"],
}
PROMPT = "Classify the following: hello world"


async def run_prompt(llm: LLMData, output_schema) -> dict:
    """Run a CDT whose single row runs PROMPT; returns the flow variables afterwards."""
    node_data = ClassificationDecisionTableNodeData(
        node_name="cdt_node",
        condition_groups=[
            ClassificationConditionGroupData(group_name="row", order=0, prompt_id="classify", next_node="next")
        ],
        prompts={
            "classify": PromptConfigData(
                prompt_text=PROMPT, llm_data=llm, output_schema=output_schema, result_variable="out"
            )
        },
    )
    subgraph = ClassificationDecisionTableNodeSubgraph(
        session_id=1,
        node_data=node_data,
        graph_builder=StateGraph(State),
        stop_event=StopEvent(),
        secrets_cryptographer=TEST_SECRETS_CRYPTOGRAPHER,
        redis_service=MagicMock(aadd_graph_message=AsyncMock()),
    ).build()
    state = {
        "state_history": [],
        "variables": DotDict({}),
        "system_variables": {"nodes": {"cdt_node": {}}, "execution_order": 0},
        "execution_counts": {},
    }
    return (await subgraph.ainvoke(state))["variables"]


def make_llm_response(content: str) -> MagicMock:
    response = MagicMock()
    response.usage.total_tokens = 3
    response.usage.prompt_tokens = 1
    response.usage.completion_tokens = 2
    response.choices = [MagicMock()]
    response.choices[0].message.content = content
    return response


@pytest.fixture
def mock_completion():
    with patch("litellm.acompletion", new_callable=AsyncMock) as completion:
        completion.return_value = make_llm_response('{"label": "positive"}')
        yield completion


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["deepseek", " DeepSeek "])
@pytest.mark.parametrize("output_schema", [OUTPUT_SCHEMA, json.dumps(OUTPUT_SCHEMA)])
async def test_deepseek_with_schema_sends_json_object_and_schema_system_message(
    mock_completion, provider, output_schema
):
    llm = LLMData(provider=provider, config=LLMConfigData(model="deepseek-chat"))

    variables = await run_prompt(llm, output_schema)

    call_kwargs = mock_completion.call_args.kwargs
    assert call_kwargs["response_format"] == {"type": "json_object"}
    messages = call_kwargs["messages"]
    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert "json" in messages[0]["content"].lower()
    assert json.dumps(OUTPUT_SCHEMA) in messages[0]["content"]
    assert messages[1] == {"role": "user", "content": PROMPT}
    assert variables["out"] == {"label": "positive"}


@pytest.mark.asyncio
async def test_non_deepseek_with_schema_sends_unchanged_json_schema(mock_completion):
    llm = LLMData(provider="openai", config=LLMConfigData(model="gpt-4o-mini"))

    await run_prompt(llm, OUTPUT_SCHEMA)

    call_kwargs = mock_completion.call_args.kwargs
    assert call_kwargs["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "cdt_prompt_output",
            "schema": OUTPUT_SCHEMA,
            "strict": True,
        },
    }
    assert call_kwargs["messages"] == [{"role": "user", "content": PROMPT}]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider, model, expected_model",
    [
        ("google_ai", "gemini/gemini-flash-latest", "gemini/gemini-flash-latest"),
        ("google_ai", "gemini-flash-latest", "gemini/gemini-flash-latest"),
        ("novita_ai", "novita/deepseek/deepseek-r1", "novita/deepseek/deepseek-r1"),
        ("aws_sagemaker", "sagemaker/some-endpoint", "sagemaker/some-endpoint"),
        ("featherless-ai", "featherless_ai/some-model", "featherless_ai/some-model"),
        ("ollama", "ollama/mistral", "ollama/mistral"),
        ("openai", "gpt-4o-mini", "gpt-4o-mini"),
        ("openai", "my-llama", "openai/my-llama"),
        # Vendor-namespaced ids stay on the row's provider, never the vendor named in the id.
        ("groq", "openai/gpt-oss-120b", "groq/openai/gpt-oss-120b"),
        ("openrouter", "anthropic/claude-sonnet-4", "openrouter/anthropic/claude-sonnet-4"),
    ],
)
async def test_model_string_routes_to_the_row_provider(
    mock_completion, provider, model, expected_model
):
    llm = LLMData(provider=provider, config=LLMConfigData(model=model))

    await run_prompt(llm, {})

    assert mock_completion.call_args.kwargs["model"] == expected_model


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["deepseek", "openai"])
@pytest.mark.parametrize("output_schema", [{}, "", "not json"])
async def test_without_schema_sends_no_response_format_and_only_user_message(
    mock_completion, provider, output_schema
):
    llm = LLMData(provider=provider, config=LLMConfigData(model="some-model"))

    await run_prompt(llm, output_schema)

    call_kwargs = mock_completion.call_args.kwargs
    assert call_kwargs["response_format"] is None
    assert call_kwargs["messages"] == [{"role": "user", "content": PROMPT}]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider, model, expected_sampling",
    [
        # Anthropic rejects temperature together with top_p.
        (" Anthropic ", "claude-sonnet-4-6", {"temperature": 0.5}),
        # The rules follow the provider litellm routes to, not the row's provider.
        ("openai", "claude-sonnet-4-6", {"temperature": 0.5}),
        ("openai", "gpt-4o-mini", {"temperature": 0.5, "top_p": 0.9}),
    ],
)
async def test_sampling_params_follow_the_routed_provider(
    mock_completion, provider, model, expected_sampling
):
    llm = LLMData(
        provider=provider,
        config=LLMConfigData(model=model, parameters={"temperature": 0.5, "top_p": 0.9}),
    )

    await run_prompt(llm, {})

    call_kwargs = mock_completion.call_args.kwargs
    assert {key: call_kwargs[key] for key in ("temperature", "top_p") if key in call_kwargs} == expected_sampling


@pytest.mark.asyncio
async def test_connection_arguments_and_the_main_secret_are_sent_to_the_provider(mock_completion):
    llm = LLMData(
        provider="bedrock",
        config=LLMConfigData(
            model="amazon.nova-pro-v1:0",
            api_key=TEST_SECRETS_CRYPTOGRAPHER.encrypt("bedrock-key"),
            connection={
                "aws_region_name": "eu-west-1",
                "api_base": "https://gateway.example",
                "aws_secret_access_key": (
                    f"epicstaff_secret({TEST_SECRETS_CRYPTOGRAPHER.encrypt('aws-secret')})"
                ),
            },
        ),
    )

    await run_prompt(llm, {})

    call_kwargs = mock_completion.call_args.kwargs
    assert call_kwargs["model"] == "bedrock/amazon.nova-pro-v1:0"
    connection_keys = ("aws_region_name", "api_base", "aws_secret_access_key", "api_key")
    assert {key: call_kwargs.get(key) for key in connection_keys} == {
        "aws_region_name": "eu-west-1",
        "api_base": "https://gateway.example",
        "aws_secret_access_key": "aws-secret",
        "api_key": "bedrock-key",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider, expected_model", [("openai", "gpt-4o-mini"), ("azure", "azure/my-deployment")]
)
async def test_deployment_id_reaches_the_provider_only_as_the_azure_model(
    mock_completion, provider, expected_model
):
    # litellm sends any call carrying a deployment_id to Azure.
    llm = LLMData(
        provider=provider,
        config=LLMConfigData(model="gpt-4o-mini", connection={"deployment_id": "my-deployment"}),
    )

    await run_prompt(llm, {})

    call_kwargs = mock_completion.call_args.kwargs
    assert call_kwargs["model"] == expected_model
    assert "deployment_id" not in call_kwargs


@pytest.mark.asyncio
async def test_config_extra_headers_are_sent_to_the_provider(mock_completion):
    headers = {"X-Gateway-Key": "gateway-token", "X-Trace": "trace-id"}
    llm = LLMData(
        provider="openai",
        config=LLMConfigData(model="gpt-4o-mini", extra_headers=headers),
    )

    await run_prompt(llm, {})

    assert mock_completion.call_args.kwargs["extra_headers"] == headers
