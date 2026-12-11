"""
Prompt-cache injection points on the LLM calls the agent loop makes.

The loop runs for real against ``FakeLLMClient``; the assertions read the model config
each call hands to the LLM client. ``tests/llm/test_prompt_cache_wire.py`` shows what
litellm sends for these points for direct Anthropic, OpenAI and OpenRouter models.
"""

from __future__ import annotations

import litellm
import pytest
from app.loop.agent_loop import DefaultAgentLoop
from app.loop.context import AgentContext
from app.loop.stop_policy import MaxIterAndNoToolCalls
from shared.models.agent_service import AgentSpec
from shared.models.ai_providers import LLMConfigData, LLMData
from tests.cancellation import never_cancelled
from tests.loop.test_default_agent_loop import (
    FakeLLMClient,
    RecordingEmitter,
    StubToolRegistry,
    _provider_error,
    text_chunks,
)
from tests.secret_sealing import agent_cryptographer

POINTS_KEY = "cache_control_injection_points"
SYSTEM_PROMPT_AND_LAST_MESSAGE = [
    {"location": "message", "index": 0},
    {"location": "message", "index": -1},
]

CLAUDE = LLMData(provider="anthropic", config=LLMConfigData(model="claude-sonnet-5-5"))
GPT = LLMData(provider="openai", config=LLMConfigData(model="gpt-5.6"))


def _context(llm: LLMData, *, fallback_llm: LLMData | None = None) -> AgentContext:
    agent = AgentSpec(
        id=1,
        name="test-agent",
        instructions="You are a test assistant.",
        llm=llm,
        fallback_llm=fallback_llm,
        prompt_caching_enabled=True,
    )
    return AgentContext(
        agent=agent,
        attachments=[],
        correlation_id="test-corr",
        is_cancelled=never_cancelled,
    )


async def _received_configs(llm_client: FakeLLMClient, context: AgentContext) -> list[dict]:
    await DefaultAgentLoop(llm_client, agent_cryptographer()).run(
        context, StubToolRegistry({}), RecordingEmitter(), MaxIterAndNoToolCalls(max_iter=5)
    )
    return llm_client.received_configs


async def test_claude_on_bedrock_gets_the_points():
    llm = LLMData(provider="bedrock", config=LLMConfigData(model="us.anthropic.claude-sonnet-5-5"))

    (config,) = await _received_configs(FakeLLMClient([text_chunks("ok")]), _context(llm))

    assert config[POINTS_KEY] == SYSTEM_PROMPT_AND_LAST_MESSAGE


@pytest.mark.parametrize(
    ("primary", "fallback", "expected_points"),
    [
        (CLAUDE, GPT, [SYSTEM_PROMPT_AND_LAST_MESSAGE, None]),
        (GPT, CLAUDE, [None, SYSTEM_PROMPT_AND_LAST_MESSAGE]),
    ],
    ids=["claude-to-gpt", "gpt-to-claude"],
)
async def test_fallback_call_follows_the_fallback_model(primary, fallback, expected_points):
    llm_client = FakeLLMClient([_provider_error(litellm.RateLimitError), text_chunks("ok")])

    configs = await _received_configs(llm_client, _context(primary, fallback_llm=fallback))

    assert [config.get(POINTS_KEY) for config in configs] == expected_points
