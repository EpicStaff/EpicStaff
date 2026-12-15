"""
Prompt caching on the wire: the agent's model config goes through the real
``LiteLLMClient`` and litellm Router, and only the HTTP transport is replaced, so the
assertions read the request litellm would send to the provider.
"""

from __future__ import annotations

import copy
import json

import httpx
import litellm
import pytest
from app.llm.litellm_client import LiteLLMClient
from app.llm.retry import RetryPolicy
from app.llm.router_pool import RouterPool
from app.loop.agent_loop import _build_model_config
from app.loop.context import AgentContext
from app.tools.registry import ToolSpec
from litellm.llms.custom_httpx.http_handler import AsyncHTTPHandler
from shared.models.agent_service import AgentSpec
from shared.models.ai_providers import LLMConfigData, LLMData
from tests.cancellation import never_cancelled
from tests.secret_sealing import agent_cryptographer, seal

EPHEMERAL = {"type": "ephemeral"}

CONVERSATION = [
    {"role": "system", "content": "Your name is Clerk. Follow the instructions."},
    {"role": "system", "content": "[context source: s3]\nreport.pdf (12 KB)"},
    {"role": "user", "content": "What time is it?"},
    {
        "role": "assistant",
        "tool_calls": [
            {
                "id": "toolu_01",
                "type": "function",
                "function": {"name": "get_time", "arguments": '{"zone": "UTC"}'},
            }
        ],
    },
    {"role": "tool", "tool_call_id": "toolu_01", "content": "12:00"},
]

TOOLS = [
    ToolSpec(
        name="get_time",
        description="Return the current time.",
        parameters_schema={"type": "object", "properties": {"zone": {"type": "string"}}},
    )
]

ANTHROPIC_RESPONSE = {
    "id": "msg_01",
    "type": "message",
    "role": "assistant",
    "model": "claude-sonnet-5-5",
    "content": [{"type": "text", "text": "It is noon."}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {"input_tokens": 20, "output_tokens": 5},
}

# What Bedrock's Converse route answers. Claude on Bedrock must not go there (it takes no
# cache_control), but answering keeps a wrong route a failed assertion, not a parse error.
CONVERSE_RESPONSE = {
    "output": {"message": {"role": "assistant", "content": [{"text": "It is noon."}]}},
    "stopReason": "end_turn",
    "usage": {"inputTokens": 20, "outputTokens": 5, "totalTokens": 25},
    "metrics": {"latencyMs": 1},
}


@pytest.fixture
def sent_requests(monkeypatch):
    """Replace litellm's HTTP transport; collect the URL and JSON body of every request."""
    requests: list[tuple[str, dict]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append((str(request.url), json.loads(request.content)))
        if request.url.path.endswith("/converse"):
            return httpx.Response(200, json=CONVERSE_RESPONSE)
        # Anthropic's API and Bedrock's Invoke route answer in the Anthropic messages format.
        return httpx.Response(200, json=ANTHROPIC_RESPONSE)

    monkeypatch.setattr(
        AsyncHTTPHandler,
        "create_async_transport",
        staticmethod(lambda **_: httpx.MockTransport(respond)),
    )
    litellm.in_memory_llm_clients_cache.flush_cache()
    yield requests
    litellm.in_memory_llm_clients_cache.flush_cache()


def _model_config(provider: str, model: str, *, parameters: dict, connection: dict | None = None) -> dict:
    agent = AgentSpec(
        id=1,
        name="Clerk",
        instructions="Follow the instructions.",
        llm=LLMData(
            provider=provider,
            config=LLMConfigData(
                model=model, api_key=seal("sk-test"), parameters=parameters, connection=connection or {}
            ),
        ),
    )
    context = AgentContext(
        agent=agent, attachments=[], correlation_id="c", is_cancelled=never_cancelled
    )
    return _build_model_config(context, agent_cryptographer(), lambda _secret: None)


async def _send(messages: list[dict], model_config: dict) -> None:
    # The agent loop calls with stream=False.
    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=RouterPool())
    async for _ in client.chat(messages, TOOLS, model_config, stream=False):
        pass


def _count_cache_control(value) -> int:
    if isinstance(value, dict):
        return ("cache_control" in value) + sum(_count_cache_control(item) for item in value.values())
    if isinstance(value, list):
        return sum(_count_cache_control(item) for item in value)
    return 0


async def _anthropic_body(sent_requests: list[tuple[str, dict]], *, parameters: dict) -> dict:
    messages = copy.deepcopy(CONVERSATION)
    await _send(messages, _model_config("anthropic", "claude-sonnet-5-5", parameters=parameters))
    assert messages == CONVERSATION, "the caller's messages were changed"
    return sent_requests[-1][1]


async def test_config_caching_is_sent_as_one_top_level_cache_control_and_no_markers(sent_requests):
    body = await _anthropic_body(sent_requests, parameters={"cache_control": EPHEMERAL})

    assert body["cache_control"] == EPHEMERAL
    assert _count_cache_control(body) == 1


async def test_a_config_without_caching_sends_no_cache_control(sent_requests):
    body = await _anthropic_body(sent_requests, parameters={})

    assert _count_cache_control(body) == 0


async def test_claude_on_bedrock_is_called_through_invoke_with_the_config_caching(sent_requests):
    model_config = _model_config(
        "bedrock",
        "anthropic.claude-sonnet-4-5-20250929-v1:0",
        parameters={"cache_control": EPHEMERAL},
        connection={"aws_region_name": "us-east-1"},
    )

    await _send(copy.deepcopy(CONVERSATION), model_config)

    ((url, body),) = sent_requests
    assert url.endswith(("/invoke", "/invoke-with-response-stream"))
    assert body["cache_control"] == EPHEMERAL
