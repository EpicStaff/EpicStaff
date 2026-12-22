"""
Unit tests for LiteLLMClient.

Router.acompletion is patched via an injected RouterPool so no real LLM
calls are made.  Streaming chunks are built with SimpleNamespace to match
the attribute-access pattern LiteLLMClient uses.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import litellm
import pytest
from litellm.llms.anthropic.chat.transformation import AnthropicConfig
from app.llm.client import LLMChunk
from app.llm.litellm_client import LiteLLMClient
from app.llm.retry import RetryPolicy
from app.llm.router_pool import RouterPool
from app.loop.agent_loop import _build_model_config
from app.loop.context import AgentContext
from app.tools.registry import ToolSpec
from shared.models.agent_service import AgentSpec
from shared.models.ai_providers import LLMConfigData, LLMData
from tests.cancellation import never_cancelled
from tests.secret_sealing import agent_cryptographer, seal

# ---------------------------------------------------------------------------
# Chunk builders
# ---------------------------------------------------------------------------


def _tc(index: int, tc_id: str | None, name: str | None, arguments: str) -> SimpleNamespace:
    return SimpleNamespace(
        index=index,
        id=tc_id,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def _chunk(
    content: str | None = None,
    tool_calls: list | None = None,
    finish_reason: str | None = None,
    usage: dict | None = None,
) -> SimpleNamespace:
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    choice = SimpleNamespace(delta=delta, finish_reason=finish_reason)
    chunk = SimpleNamespace(choices=[choice])
    chunk.usage = SimpleNamespace(**usage) if usage else None
    return chunk


async def _aiter(items):
    for item in items:
        yield item


def make_pool_with_router(router: MagicMock) -> RouterPool:
    """Return a RouterPool stub that always returns ``router``."""
    pool = MagicMock(spec=RouterPool)
    pool.get = AsyncMock(return_value=router)
    return pool


def make_router(chunks: list) -> MagicMock:
    """Return a Router mock whose acompletion returns an async iterator of chunks."""
    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]
    router.acompletion = AsyncMock(return_value=_aiter(chunks))
    return router


async def collect(client: LiteLLMClient, messages, tools, model_config, **kw) -> list[LLMChunk]:
    chunks = []
    async for chunk in client.chat(messages, tools, model_config, stream=True, **kw):
        chunks.append(chunk)
    return chunks


MODEL_CONFIG = {"model": "gpt-4o", "connection": {"api_key": "sk-test"}}
MESSAGES = [{"role": "user", "content": "hello"}]


# ---------------------------------------------------------------------------
# Tests — plain text streaming
# ---------------------------------------------------------------------------


async def test_plain_text_chunks_yielded():
    """Text deltas produce one LLMChunk(delta_text=...) each; finish_reason at end."""
    chunks_in = [
        _chunk(content="Hello"),
        _chunk(content=" world"),
        _chunk(finish_reason="stop"),
    ]
    router = make_router(chunks_in)
    pool = make_pool_with_router(router)

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(client, MESSAGES, [], MODEL_CONFIG)

    text_chunks = [c for c in result if c.delta_text]
    assert [c.delta_text for c in text_chunks] == ["Hello", " world"]

    finish_chunks = [c for c in result if c.finish_reason]
    assert len(finish_chunks) == 1
    assert finish_chunks[0].finish_reason == "stop"


# ---------------------------------------------------------------------------
# Tests — tool-call fragments
# ---------------------------------------------------------------------------


async def test_single_tool_call_fragments_have_stable_id_and_name():
    """First fragment seeds id+name; subsequent fragments use the seeded values."""
    chunks_in = [
        _chunk(tool_calls=[_tc(0, "call_abc", "get_time", "")]),
        _chunk(tool_calls=[_tc(0, None, None, '{"tz":')]),
        _chunk(tool_calls=[_tc(0, None, None, '"UTC"}')]),
        _chunk(finish_reason="tool_calls"),
    ]
    router = make_router(chunks_in)
    pool = make_pool_with_router(router)

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(client, MESSAGES, [], MODEL_CONFIG)

    tc_fragments = [c for c in result if c.tool_call_fragment]
    assert len(tc_fragments) == 3

    for fragment in tc_fragments:
        assert fragment.tool_call_fragment.id == "call_abc"
        assert fragment.tool_call_fragment.name == "get_time"

    assert tc_fragments[0].tool_call_fragment.arguments_delta == ""
    assert tc_fragments[1].tool_call_fragment.arguments_delta == '{"tz":'
    assert tc_fragments[2].tool_call_fragment.arguments_delta == '"UTC"}'


async def test_parallel_tool_calls_routed_by_index():
    """Index 0 and index 1 fragments each carry their own id and name."""
    chunks_in = [
        _chunk(
            tool_calls=[
                _tc(0, "call_a1", "tool_a", ""),
                _tc(1, "call_b1", "tool_b", ""),
            ]
        ),
        _chunk(
            tool_calls=[
                _tc(0, None, None, '{"x":1}'),
                _tc(1, None, None, '{"y":2}'),
            ]
        ),
        _chunk(finish_reason="tool_calls"),
    ]
    router = make_router(chunks_in)
    pool = make_pool_with_router(router)

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(client, MESSAGES, [], MODEL_CONFIG)

    tc_fragments = [c for c in result if c.tool_call_fragment]
    a_fragments = [
        f.tool_call_fragment for f in tc_fragments if f.tool_call_fragment.id == "call_a1"
    ]
    b_fragments = [
        f.tool_call_fragment for f in tc_fragments if f.tool_call_fragment.id == "call_b1"
    ]

    assert len(a_fragments) == 2
    assert len(b_fragments) == 2

    assert all(f.name == "tool_a" for f in a_fragments)
    assert all(f.name == "tool_b" for f in b_fragments)


async def test_synthetic_id_generated_when_none_on_first_fragment():
    """If the first fragment has id=None, a stable synthetic id is generated."""
    chunks_in = [
        _chunk(tool_calls=[_tc(0, None, "mystery_tool", "")]),
        _chunk(tool_calls=[_tc(0, None, None, '{"k":"v"}')]),
        _chunk(finish_reason="tool_calls"),
    ]
    router = make_router(chunks_in)
    pool = make_pool_with_router(router)

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(client, MESSAGES, [], MODEL_CONFIG)

    tc_fragments = [c.tool_call_fragment for c in result if c.tool_call_fragment]
    assert len(tc_fragments) == 2

    synth_id = tc_fragments[0].id
    assert synth_id.startswith("call_")
    assert len(synth_id) == len("call_") + 8

    assert tc_fragments[1].id == synth_id


# ---------------------------------------------------------------------------
# Tests — tool list transformation
# ---------------------------------------------------------------------------


async def test_tools_transformed_to_litellm_format():
    """ToolSpec list is transformed to {"type": "function", "function": {...}} shape."""
    spec = ToolSpec(
        name="my_tool",
        description="does stuff",
        parameters_schema={"type": "object", "properties": {}},
    )

    recorded_calls = []
    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]

    async def capturing_acompletion(**kwargs):
        recorded_calls.append(kwargs)
        return _aiter([_chunk(content="ok"), _chunk(finish_reason="stop")])

    router.acompletion = capturing_acompletion
    pool = make_pool_with_router(router)

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    await collect(client, MESSAGES, [spec], MODEL_CONFIG)

    assert len(recorded_calls) == 1
    tools_arg = recorded_calls[0]["tools"]
    assert tools_arg == [
        {
            "type": "function",
            "function": {
                "name": "my_tool",
                "description": "does stuff",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]


async def test_empty_tools_passes_none():
    """Empty tools list passes tools=None to acompletion."""
    recorded_calls = []
    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]

    async def capturing_acompletion(**kwargs):
        recorded_calls.append(kwargs)
        return _aiter([_chunk(finish_reason="stop")])

    router.acompletion = capturing_acompletion
    pool = make_pool_with_router(router)

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    await collect(client, MESSAGES, [], MODEL_CONFIG)

    assert recorded_calls[0]["tools"] is None


# ---------------------------------------------------------------------------
# Tests — retry integration
# ---------------------------------------------------------------------------


async def test_retryable_error_retried_successfully(monkeypatch):
    """First call raises RateLimitError; second call succeeds. Only success chunks yielded."""

    async def fake_sleep(delay):
        pass

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    call_count = [0]
    success_chunks = [_chunk(content="hi"), _chunk(finish_reason="stop")]

    async def flaky_acompletion(**kwargs):
        call_count[0] += 1
        if call_count[0] == 1:
            raise litellm.RateLimitError("throttled", llm_provider="openai", model="gpt-4o")
        return _aiter(success_chunks)

    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]
    router.acompletion = flaky_acompletion
    pool = make_pool_with_router(router)

    policy = RetryPolicy(max_retries=3, base_delay=1.0, max_delay=30.0, jitter=0.0)
    client = LiteLLMClient(retry=policy, pool=pool)
    result = await collect(client, MESSAGES, [], MODEL_CONFIG)

    assert call_count[0] == 2
    text_chunks = [c for c in result if c.delta_text]
    assert len(text_chunks) == 1
    assert text_chunks[0].delta_text == "hi"


async def test_non_retryable_error_raises_immediately(monkeypatch):
    """AuthenticationError is not retried and propagates to the caller."""
    slept = []

    async def fake_sleep(delay):
        slept.append(delay)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    async def bad_acompletion(**kwargs):
        raise litellm.AuthenticationError("bad key", llm_provider="openai", model="gpt-4o")

    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]
    router.acompletion = bad_acompletion
    pool = make_pool_with_router(router)

    policy = RetryPolicy(max_retries=3)
    client = LiteLLMClient(retry=policy, pool=pool)

    with pytest.raises(litellm.AuthenticationError):
        await collect(client, MESSAGES, [], MODEL_CONFIG)

    assert slept == []


async def test_runtime_config_max_retry_limit_zero_no_retry(monkeypatch):
    """runtime_config={"max_retry_limit": 0} disables retries even on retryable errors."""
    slept = []

    async def fake_sleep(delay):
        slept.append(delay)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    call_count = [0]

    async def always_fails(**kwargs):
        call_count[0] += 1
        raise litellm.RateLimitError("throttled", llm_provider="openai", model="gpt-4o")

    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]
    router.acompletion = always_fails
    pool = make_pool_with_router(router)

    client = LiteLLMClient(retry=RetryPolicy(max_retries=5), pool=pool)

    with pytest.raises(litellm.RateLimitError):
        await collect(
            client,
            MESSAGES,
            [],
            MODEL_CONFIG,
            runtime_config={"max_retry_limit": 0},
        )

    assert call_count[0] == 1
    assert slept == []


async def test_runtime_config_max_rpm_passed_to_pool():
    """runtime_config={"max_rpm": 60} is forwarded as rpm to pool.get."""
    captured_rpm = []

    async def capturing_get(model, model_config, rpm):
        captured_rpm.append(rpm)
        router = MagicMock()
        router.model_list = [{"model_name": "synth-model-001"}]
        router.acompletion = AsyncMock(return_value=_aiter([_chunk(finish_reason="stop")]))
        return router

    pool = MagicMock(spec=RouterPool)
    pool.get = capturing_get

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    await collect(
        client,
        MESSAGES,
        [],
        MODEL_CONFIG,
        runtime_config={"max_rpm": 60},
    )

    assert captured_rpm == [60]


# ---------------------------------------------------------------------------
# Tests — usage chunk
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("chunks_in", "expected"),
    [
        (
            [_chunk(content="hi"), _chunk(finish_reason="stop", usage={"prompt_tokens": 5, "completion_tokens": 3})],
            (5, 3, 8),
        ),
        (
            # A terminal usage-only chunk arrives with no choices.
            [
                _chunk(content="hello"),
                SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=10, completion_tokens=4, total_tokens=14)),
                _chunk(finish_reason="stop"),
            ],
            (10, 4, 14),
        ),
    ],
    ids=["usage-on-finish-chunk", "usage-only-chunk"],
)
async def test_usage_is_yielded_once(chunks_in, expected):
    router = make_router(chunks_in)

    result = await collect(LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=make_pool_with_router(router)), MESSAGES, [], MODEL_CONFIG)

    (usage_chunk,) = [chunk for chunk in result if chunk.usage is not None]
    usage = usage_chunk.usage
    assert (usage["prompt_tokens"], usage["completion_tokens"], usage["total_tokens"]) == expected


async def test_stream_options_include_usage_passed_to_acompletion():
    """acompletion is called with stream_options={"include_usage": True}."""
    recorded_calls = []
    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]

    async def capturing_acompletion(**kwargs):
        recorded_calls.append(kwargs)
        return _aiter([_chunk(finish_reason="stop")])

    router.acompletion = capturing_acompletion
    pool = make_pool_with_router(router)

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    await collect(client, MESSAGES, [], MODEL_CONFIG)

    assert recorded_calls[0]["stream_options"] == {"include_usage": True}


# ---------------------------------------------------------------------------
# Tests — cached_prompt_tokens extraction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("usage", "expected_cached"),
    [
        ({"prompt_tokens_details": {"cached_tokens": 40}}, 40),
        ({"prompt_tokens_details": SimpleNamespace(cached_tokens=25)}, 25),
        # Anthropic reports cache reads as a top-level field.
        ({"cache_read_input_tokens": 15}, 15),
        ({}, 0),
    ],
    ids=["details-dict", "details-object", "anthropic-top-level", "none"],
)
async def test_cached_prompt_tokens_are_read_from_any_provider_shape(usage, expected_cached):
    router = make_router([_chunk(finish_reason="stop", usage={"prompt_tokens": 100, "completion_tokens": 20, **usage})])

    result = await collect(LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=make_pool_with_router(router)), MESSAGES, [], MODEL_CONFIG)

    (usage_chunk,) = [chunk for chunk in result if chunk.usage is not None]
    assert usage_chunk.usage["cached_prompt_tokens"] == expected_cached


# ---------------------------------------------------------------------------
# Tests — total_cost_usd
# ---------------------------------------------------------------------------


async def test_usage_cost_computed_from_mocked_price_map():
    """cost_per_token is called with the REAL model string (never the Router's
    synthetic hash name) and correct token kwargs; total_cost_usd sums the
    two returned costs."""
    chunks_in = [
        _chunk(
            finish_reason="stop",
            usage={
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "cache_read_input_tokens": 15,
            },
        ),
    ]
    router = make_router(chunks_in)
    pool = make_pool_with_router(router)

    with patch("app.llm.litellm_client.litellm.cost_per_token") as cost_per_token:
        cost_per_token.return_value = (0.001, 0.002)

        client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
        result = await collect(client, MESSAGES, [], MODEL_CONFIG)

    usage_chunks = [c for c in result if c.usage is not None]
    assert len(usage_chunks) == 1
    assert usage_chunks[0].usage["total_cost_usd"] == pytest.approx(0.003)

    assert cost_per_token.call_args.kwargs["model"] == "gpt-4o"


def _price(model: str, field: str) -> float:
    return litellm.model_cost[model][field]


def _anthropic_usage(*, plain: int, cache_read: int, write_5m: int, write_1h: int) -> dict:
    """Usage as litellm normalizes an Anthropic / Bedrock Claude response."""
    cache_write = write_5m + write_1h
    return {
        "prompt_tokens": plain + cache_read + cache_write,
        "completion_tokens": 50,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
        "prompt_tokens_details": {
            "cached_tokens": cache_read,
            "cache_creation_tokens": cache_write,
            "cache_creation_token_details": {
                "ephemeral_5m_input_tokens": write_5m,
                "ephemeral_1h_input_tokens": write_1h,
            },
        },
    }


def _claude_cost(model: str, *, plain: int, cache_read: int, write_5m: int, write_1h: int) -> float:
    return (
        plain * _price(model, "input_cost_per_token")
        + cache_read * _price(model, "cache_read_input_token_cost")
        + write_5m * _price(model, "cache_creation_input_token_cost")
        + write_1h * _price(model, "cache_creation_input_token_cost_above_1hr")
        + 50 * _price(model, "output_cost_per_token")
    )


CLAUDE_MODELS = ["claude-sonnet-4-5", "anthropic.claude-sonnet-4-5-20250929-v1:0"]


@pytest.mark.parametrize("model", CLAUDE_MODELS, ids=["anthropic", "bedrock"])
@pytest.mark.parametrize(
    ("write_5m", "write_1h"),
    [(3000, 0), (0, 3000), (1000, 2000)],
    ids=["5m-cache-write", "1h-cache-write", "mixed-cache-write"],
)
async def test_usage_cost_prices_claude_cache_writes_at_their_own_rate(model, write_5m, write_1h):
    """Cache writes cost more than plain input, and 1h writes more than 5m ones;
    the price map is the real bundled one so a dropped cache-write count shows."""
    usage = _anthropic_usage(plain=100, cache_read=2000, write_5m=write_5m, write_1h=write_1h)
    pool = make_pool_with_router(make_router([_chunk(finish_reason="stop", usage=usage)]))

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(client, MESSAGES, [], {"model": model, "connection": {"api_key": "sk-test"}})

    (usage_chunk,) = [c for c in result if c.usage is not None]
    expected = _claude_cost(model, plain=100, cache_read=2000, write_5m=write_5m, write_1h=write_1h)
    assert usage_chunk.usage["total_cost_usd"] == pytest.approx(expected)


@pytest.mark.parametrize("model", ["gpt-4o", "gemini/gemini-2.5-pro"])
async def test_usage_cost_prices_cached_reads_for_providers_without_cache_writes(model):
    usage = {
        "prompt_tokens": 2100,
        "completion_tokens": 50,
        "prompt_tokens_details": {"cached_tokens": 2000},
    }
    pool = make_pool_with_router(make_router([_chunk(finish_reason="stop", usage=usage)]))

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(client, MESSAGES, [], {"model": model, "connection": {"api_key": "sk-test"}})

    (usage_chunk,) = [c for c in result if c.usage is not None]
    expected = (
        100 * _price(model, "input_cost_per_token")
        + 2000 * _price(model, "cache_read_input_token_cost")
        + 50 * _price(model, "output_cost_per_token")
    )
    assert usage_chunk.usage["total_cost_usd"] == pytest.approx(expected)


async def test_usage_cost_prices_top_level_only_anthropic_cache_fields():
    usage = {
        "prompt_tokens": 5100,
        "completion_tokens": 50,
        "cache_read_input_tokens": 2000,
        "cache_creation_input_tokens": 3000,
    }
    model = "claude-sonnet-4-5"
    pool = make_pool_with_router(make_router([_chunk(finish_reason="stop", usage=usage)]))

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(client, MESSAGES, [], {"model": model, "connection": {"api_key": "sk-test"}})

    (usage_chunk,) = [c for c in result if c.usage is not None]
    expected = _claude_cost(model, plain=100, cache_read=2000, write_5m=3000, write_1h=0)
    assert usage_chunk.usage["total_cost_usd"] == pytest.approx(expected)


async def test_usage_cost_for_claude_cache_write_matches_the_published_rates():
    """Hard-coded dollars: 100 input, 2000 cache-read, 3000 5m cache-write, 50 output."""
    usage = _anthropic_usage(plain=100, cache_read=2000, write_5m=3000, write_1h=0)
    pool = make_pool_with_router(make_router([_chunk(finish_reason="stop", usage=usage)]))

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(
        client, MESSAGES, [], {"model": "claude-sonnet-4-5", "connection": {"api_key": "sk-test"}}
    )

    (usage_chunk,) = [c for c in result if c.usage is not None]
    assert usage_chunk.usage["total_cost_usd"] == pytest.approx(0.01290)


async def test_usage_cost_handles_nested_usage_details_given_as_objects():
    usage = _anthropic_usage(plain=100, cache_read=2000, write_5m=0, write_1h=3000)
    usage["prompt_tokens_details"]["cache_creation_token_details"] = SimpleNamespace(
        **usage["prompt_tokens_details"]["cache_creation_token_details"]
    )
    usage["prompt_tokens_details"] = SimpleNamespace(**usage["prompt_tokens_details"])
    model = "claude-sonnet-4-5"
    pool = make_pool_with_router(make_router([_chunk(finish_reason="stop", usage=usage)]))

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(client, MESSAGES, [], {"model": model, "connection": {"api_key": "sk-test"}})

    (usage_chunk,) = [c for c in result if c.usage is not None]
    expected = _claude_cost(model, plain=100, cache_read=2000, write_5m=0, write_1h=3000)
    assert usage_chunk.usage["total_cost_usd"] == pytest.approx(expected)


async def test_usage_cost_defaults_to_zero_when_price_lookup_raises():
    """Unmapped/self-hosted models raise inside litellm; swallowed to 0.0 and
    the stream still completes."""
    chunks_in = [
        _chunk(content="hi"),
        _chunk(finish_reason="stop", usage={"prompt_tokens": 5, "completion_tokens": 3}),
    ]
    router = make_router(chunks_in)
    pool = make_pool_with_router(router)

    with patch("app.llm.litellm_client.litellm.cost_per_token") as cost_per_token:
        cost_per_token.side_effect = ValueError("unmapped model")

        client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
        result = await collect(client, MESSAGES, [], MODEL_CONFIG)

    usage_chunks = [c for c in result if c.usage is not None]
    assert len(usage_chunks) == 1
    assert usage_chunks[0].usage["total_cost_usd"] == 0.0

    text_chunks = [c for c in result if c.delta_text]
    assert text_chunks[0].delta_text == "hi"


def _model_config_from_llm_config(provider: str, llm_config: LLMConfigData) -> dict:
    agent = AgentSpec(
        id=1,
        name="a",
        instructions="i",
        llm=LLMData(provider=provider, config=llm_config),
    )
    return _build_model_config(
        AgentContext(agent=agent, attachments=[], correlation_id="c", is_cancelled=never_cancelled),
        agent_cryptographer(),
        lambda value: None,
    )


async def _acompletion_kwargs_for(model_config: dict) -> dict:
    router = make_router([_chunk(finish_reason="stop")])
    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=make_pool_with_router(router))
    await collect(client, MESSAGES, [], model_config)
    router.acompletion.assert_awaited_once()
    return router.acompletion.call_args.kwargs


async def test_reasoning_effort_reaches_router_acompletion():
    model_config = _model_config_from_llm_config(
        "openai",
        LLMConfigData(model="gpt-5-mini", api_key=seal("sk-test"), parameters={"reasoning_effort": "low"}),
    )

    acompletion_kwargs = await _acompletion_kwargs_for(model_config)

    assert acompletion_kwargs["reasoning_effort"] == "low"
    assert "api_key" not in acompletion_kwargs


async def test_unset_reasoning_effort_is_not_sent_to_router_acompletion():
    model_config = _model_config_from_llm_config(
        "openai", LLMConfigData(model="gpt-4o", api_key=seal("sk-test"))
    )

    acompletion_kwargs = await _acompletion_kwargs_for(model_config)

    assert "reasoning_effort" not in acompletion_kwargs


async def test_azure_connection_stays_off_router_acompletion_and_extra_headers_reach_it():
    model_config = _model_config_from_llm_config(
        "azure",
        LLMConfigData(
            model="gpt-4o",
            api_key=seal("sk-test"),
            connection={
                "api_base": "https://example.openai.azure.com",
                "api_version": "2025-01-01-preview",
                "deployment_id": "my-deployment",
            },
            extra_headers={"X-Team": "core"},
        ),
    )

    acompletion_kwargs = await _acompletion_kwargs_for(model_config)

    assert model_config["model"] == "azure/my-deployment"
    assert acompletion_kwargs["extra_headers"] == {"X-Team": "core"}
    for connection_argument in ("api_key", "api_base", "api_version", "deployment_id", "connection"):
        assert connection_argument not in acompletion_kwargs


async def test_router_receives_the_decrypted_api_key_and_one_router_serves_every_sealing_of_it():
    """Full path: sealed LLM config -> _build_model_config -> LiteLLMClient -> RouterPool.

    django_app seals each run's key afresh, so two runs carry different ciphertexts of
    one key; both must reach the same Router, built with the plaintext key.
    """
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok", tool_calls=None), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
    )
    built_model_lists = []

    def build_router(model_list, **kwargs):
        built_model_lists.append(model_list)
        router = MagicMock()
        router.model_list = model_list
        router.acompletion = AsyncMock(return_value=response)
        return router

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=RouterPool())
    with patch("app.llm.router_pool.Router", side_effect=build_router):
        for _ in range(2):
            model_config = _model_config_from_llm_config(
                "openai", LLMConfigData(model="gpt-4o", api_key=seal("sk-live-key"))
            )
            [chunk async for chunk in client.chat(MESSAGES, [], model_config, stream=False)]

    (model_list,) = built_model_lists
    assert model_list[0]["litellm_params"]["api_key"] == "sk-live-key"


async def test_config_prices_are_in_model_config_only_when_set():
    priced = _model_config_from_llm_config(
        "openai",
        LLMConfigData(
            model="gpt-4o", api_key=seal("sk-test"), input_cost_per_token=0.001, output_cost_per_token=0.002
        ),
    )
    unpriced = _model_config_from_llm_config(
        "openai", LLMConfigData(model="gpt-4o", api_key=seal("sk-test"))
    )

    assert priced["input_cost_per_token"] == 0.001
    assert priced["output_cost_per_token"] == 0.002
    assert "input_cost_per_token" not in unpriced
    assert "output_cost_per_token" not in unpriced


async def test_llm_config_prices_cost_the_usage_and_never_reach_the_provider():
    """Full path: LLM config -> _build_model_config -> LiteLLMClient, provider boundary mocked."""
    model_config = _model_config_from_llm_config(
        "openai",
        LLMConfigData(
            model="epicstaff-test-gateway-model-without-price",
            api_key=seal("sk-test"),
            input_cost_per_token=0.001,
            output_cost_per_token=0.002,
        ),
    )
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok", tool_calls=None), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120),
    )
    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]
    router.acompletion = AsyncMock(return_value=response)
    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=make_pool_with_router(router))

    result = [chunk async for chunk in client.chat(MESSAGES, [], model_config, stream=False)]

    usage_chunks = [c for c in result if c.usage is not None]
    assert usage_chunks[0].usage["total_cost_usd"] == pytest.approx(0.14)
    provider_kwargs = router.acompletion.call_args.kwargs
    assert "input_cost_per_token" not in provider_kwargs
    assert "output_cost_per_token" not in provider_kwargs


# ---------------------------------------------------------------------------
# Tests — per-config token prices
# ---------------------------------------------------------------------------

UNPRICED_MODEL = "openai/epicstaff-test-gateway-model-without-price"
PRICED_MODEL_CONFIG = {
    "model": UNPRICED_MODEL,
    "connection": {"api_key": "sk-test"},
    "input_cost_per_token": 0.001,
    "output_cost_per_token": 0.002,
}


def _anthropic_cache_usage(*, input_tokens: int, cache_read: int, cache_write: int, output_tokens: int):
    """An Anthropic API usage block, normalized by litellm's own Anthropic transformation."""
    return AnthropicConfig().calculate_usage(
        {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_input_tokens": cache_read,
            "cache_creation_input_tokens": cache_write,
        },
        None,
    )


def _non_streamed_response(usage) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok", tool_calls=None), finish_reason="stop")],
        usage=usage,
    )


async def _usage_of_response(usage, model_config: dict) -> dict:
    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]
    router.acompletion = AsyncMock(return_value=_non_streamed_response(usage))
    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=make_pool_with_router(router))

    result = [chunk async for chunk in client.chat(MESSAGES, [], model_config, stream=False)]

    (usage_chunk,) = [chunk for chunk in result if chunk.usage is not None]
    return usage_chunk.usage


@pytest.mark.parametrize(
    "usage",
    [
        pytest.param(
            _anthropic_cache_usage(input_tokens=100, cache_read=40, cache_write=60, output_tokens=20),
            id="anthropic",
        ),
        pytest.param(
            {
                "prompt_tokens": 200,
                "completion_tokens": 20,
                "total_tokens": 220,
                "prompt_tokens_details": {"cached_tokens": 40, "cache_creation_tokens": 60},
            },
            id="openai-shaped-details",
        ),
    ],
)
async def test_usage_reports_cache_writes_and_prompt_tokens_include_both_cache_counts(usage):
    reported = await _usage_of_response(usage, MODEL_CONFIG)

    assert reported.get("cache_write_prompt_tokens") == 60
    assert reported["cached_prompt_tokens"] == 40
    assert reported["prompt_tokens"] == 200


@pytest.mark.parametrize(
    ("cache_prices", "expected_cost"),
    [
        pytest.param({"cache_read_cost_per_token": 1e-7, "cache_write_cost_per_token": 1.25e-6}, 0.000765, id="both-cache-prices"),
        pytest.param({}, 0.0011, id="no-cache-prices-bill-at-input-price"),
        pytest.param({"cache_read_cost_per_token": 1e-7}, 0.00074, id="cache-write-at-input-price"),
    ],
)
async def test_config_prices_charge_cache_reads_and_writes_at_their_own_price_or_the_input_price(
    cache_prices, expected_cost
):
    """1000 prompt tokens (500 plain, 400 cache reads, 100 cache writes) and 50 completion
    tokens, at 1e-6 input and 2e-6 output; full path from the LLM config."""
    model_config = _model_config_from_llm_config(
        "openai",
        LLMConfigData(
            model="epicstaff-test-gateway-model-without-price",
            api_key=seal("sk-test"),
            input_cost_per_token=1e-6,
            output_cost_per_token=2e-6,
            **cache_prices,
        ),
    )
    usage = _anthropic_cache_usage(input_tokens=500, cache_read=400, cache_write=100, output_tokens=50)

    reported = await _usage_of_response(usage, model_config)

    assert reported["total_cost_usd"] == pytest.approx(expected_cost, rel=1e-9)


async def test_usage_cost_prefers_the_config_prices_over_the_price_map():
    chunks_in = [
        _chunk(finish_reason="stop", usage={"prompt_tokens": 10, "completion_tokens": 5}),
    ]
    pool = make_pool_with_router(make_router(chunks_in))
    model_config = {**PRICED_MODEL_CONFIG, "model": "openai/gpt-4o"}

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(client, MESSAGES, [], model_config)

    usage_chunks = [c for c in result if c.usage is not None]
    assert usage_chunks[0].usage["total_cost_usd"] == pytest.approx(10 * 0.001 + 5 * 0.002)


@pytest.mark.parametrize(
    "prices",
    [{"input_cost_per_token": 0.001}, {"output_cost_per_token": 0.002}],
    ids=["input-only", "output-only"],
)
async def test_usage_cost_falls_back_to_the_price_map_without_both_prices(prices):
    chunks_in = [
        _chunk(finish_reason="stop", usage={"prompt_tokens": 10, "completion_tokens": 5}),
    ]
    pool = make_pool_with_router(make_router(chunks_in))
    model_config = {"model": "openai/gpt-4o", "connection": {"api_key": "sk-test"}, **prices}

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(client, MESSAGES, [], model_config)

    prompt_cost, completion_cost = litellm.cost_per_token(
        model="openai/gpt-4o", prompt_tokens=10, completion_tokens=5
    )
    usage_chunks = [c for c in result if c.usage is not None]
    assert usage_chunks[0].usage["total_cost_usd"] == pytest.approx(prompt_cost + completion_cost)
    assert usage_chunks[0].usage["total_cost_usd"] > 0


async def test_unpriced_model_without_config_prices_costs_zero():
    chunks_in = [
        _chunk(finish_reason="stop", usage={"prompt_tokens": 10, "completion_tokens": 5}),
    ]
    pool = make_pool_with_router(make_router(chunks_in))

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    result = await collect(client, MESSAGES, [], {"model": UNPRICED_MODEL, "connection": {"api_key": "sk-test"}})

    usage_chunks = [c for c in result if c.usage is not None]
    assert usage_chunks[0].usage["total_cost_usd"] == 0.0


async def test_token_prices_are_not_forwarded_to_acompletion():
    recorded_calls = []
    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]

    async def capturing_acompletion(**kwargs):
        recorded_calls.append(kwargs)
        return _aiter([_chunk(finish_reason="stop")])

    router.acompletion = capturing_acompletion
    pool = make_pool_with_router(router)

    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=pool)
    await collect(
        client,
        MESSAGES,
        [],
        {
            **PRICED_MODEL_CONFIG,
            "cache_read_cost_per_token": 1e-7,
            "cache_write_cost_per_token": 1.25e-6,
            "temperature": 0.3,
        },
    )

    for price_field in (
        "input_cost_per_token",
        "output_cost_per_token",
        "cache_read_cost_per_token",
        "cache_write_cost_per_token",
    ):
        assert price_field not in recorded_calls[0]
    assert recorded_calls[0]["temperature"] == 0.3


# Tests — non-streamed response
# ---------------------------------------------------------------------------


async def test_non_streamed_response_is_split_into_chunks():
    # Shape of litellm's Responses API bridge: text and tool calls arrive as separate choices.
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(message=SimpleNamespace(content="checking", tool_calls=None), finish_reason="stop"),
            SimpleNamespace(
                message=SimpleNamespace(
                    content=None,
                    tool_calls=[
                        SimpleNamespace(id="call_x", function=SimpleNamespace(name="get_time", arguments='{"tz":"UTC"}')),
                        SimpleNamespace(id=None, function=SimpleNamespace(name="ping", arguments="{}")),
                    ],
                ),
                finish_reason="tool_calls",
            )
        ],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=4, total_tokens=14),
    )
    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]
    router.acompletion = AsyncMock(return_value=response)
    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=make_pool_with_router(router))

    result = [chunk async for chunk in client.chat(MESSAGES, [], MODEL_CONFIG, stream=False)]

    text, first_call, second_call, usage, finish = result
    assert text.delta_text == "checking"
    assert (first_call.tool_call_fragment.id, first_call.tool_call_fragment.name) == ("call_x", "get_time")
    assert first_call.tool_call_fragment.arguments_delta == '{"tz":"UTC"}'
    assert second_call.tool_call_fragment.id.startswith("call_")
    assert usage.usage["total_tokens"] == 14
    assert "total_cost_usd" in usage.usage
    assert finish.finish_reason == "tool_calls"
    request = router.acompletion.call_args.kwargs
    assert request["stream"] is False
    assert "stream_options" not in request


async def test_non_streamed_usage_cost_uses_the_config_prices():
    """The agent loop calls with stream=False, so config prices must reach that path too."""
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok", tool_calls=None), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120),
    )
    router = MagicMock()
    router.model_list = [{"model_name": "synth-model-001"}]
    router.acompletion = AsyncMock(return_value=response)
    client = LiteLLMClient(retry=RetryPolicy(max_retries=0), pool=make_pool_with_router(router))

    result = [chunk async for chunk in client.chat(MESSAGES, [], PRICED_MODEL_CONFIG, stream=False)]

    usage_chunks = [c for c in result if c.usage is not None]
    assert usage_chunks[0].usage["total_cost_usd"] == pytest.approx(100 * 0.001 + 20 * 0.002)
