"""
LiteLLMClient: concrete ``LLMClient`` backed by LiteLLM Router.

Composes ``RouterPool`` (per-deployment rpm enforcement) and ``RetryPolicy``
(exponential backoff on transient errors).  Normalizes LiteLLM streamed chunks
or a single non-streamed response into the ``LLMChunk`` schema consumed by
``AgentLoop``.

Default max-retry count is read from ``AGENT_DEFAULT_MAX_RETRIES`` env var via
``settings.load_settings()`` on first need; override via the ``retry`` param.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator

import litellm
from litellm.types.utils import Usage
from loguru import logger

from app.llm.client import LLMChunk, LLMClient, ToolCallFragment
from app.llm.retry import RetryPolicy
from app.llm.router_pool import CONNECTION_KEY, RouterPool, get_router_pool
from app.logging_utils import redact
from app.monitoring.metrics import LLM_CALL_ATTEMPTS, LLM_CALL_DURATION, LLM_CALLS
from shared.bench_log import BENCH_LEVEL
from shared.spend import custom_price_cost

_PRICE_KEYS = (
    "input_cost_per_token",
    "output_cost_per_token",
    "cache_read_cost_per_token",
    "cache_write_cost_per_token",
)

# The token prices are cost-only: litellm's completion call would take them as
# custom pricing and register them in its process-wide price map.
_STRIPPED_MODEL_CONFIG_KEYS = frozenset(
    {
        "model",
        # The connection arguments and main secret live on the Router deployment.
        CONNECTION_KEY,
        "max_retry_limit",
        "max_rpm",
        *_PRICE_KEYS,
    }
)


_USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens", "total_cost_usd")


async def _bench_llm_span(
    chunks: AsyncIterator[LLMChunk], model: str | None
) -> AsyncIterator[LLMChunk]:
    """Re-yield `chunks`, logging BENCH llm_start/llm_end around the whole call (retries and full
    stream consumption included) so the benchmark can measure real LLM wall time."""
    logger.log(BENCH_LEVEL, "bench {checkpoint}", checkpoint="llm_start", model=model)
    usage: dict = {}
    error_type = None
    try:
        async for chunk in chunks:
            if chunk.usage:
                usage = chunk.usage
            yield chunk
    except GeneratorExit:
        raise
    except BaseException as error:
        error_type = type(error).__name__
        raise
    finally:
        logger.log(
            BENCH_LEVEL,
            "bench {checkpoint}",
            checkpoint="llm_end",
            model=model,
            ok=error_type is None,
            error_type=error_type,
            **{field: usage.get(field) for field in _USAGE_FIELDS},
        )


def _prompt_tokens_details(data: dict) -> dict:
    """Return ``prompt_tokens_details`` as a dict; it may still be an object
    (SimpleNamespace/pydantic model) depending on how the caller normalized ``usage``."""
    details = data.get("prompt_tokens_details")

    if details is not None and not isinstance(details, dict):
        details = details.model_dump() if hasattr(details, "model_dump") else vars(details)

    return details or {}


def _cached_prompt_tokens(data: dict) -> int:
    """Extract prompt-cache READ tokens from a normalized usage dict.

    OpenAI-style: nested under ``prompt_tokens_details.cached_tokens``.
    Anthropic-style responses expose a top-level ``cache_read_input_tokens``
    fallback instead.
    """
    cached = _prompt_tokens_details(data).get("cached_tokens")

    if cached:
        return int(cached)

    # Anthropic-style top-level fallback when details are absent.
    return int(data.get("cache_read_input_tokens") or 0)


def _cache_write_prompt_tokens(data: dict) -> int:
    """Extract prompt-cache WRITE tokens: Anthropic's top-level
    ``cache_creation_input_tokens``, else ``prompt_tokens_details.cache_creation_tokens``.

    litellm already counts them inside ``prompt_tokens``, as it does cache reads.
    """
    cache_write = data.get("cache_creation_input_tokens")

    if cache_write is None:
        cache_write = _prompt_tokens_details(data).get("cache_creation_tokens")

    return int(cache_write or 0)


def _usage_dict(usage) -> dict:
    """Normalize a litellm Usage object / SimpleNamespace / dict to plain token counts."""
    if isinstance(usage, dict):
        data = usage
    elif hasattr(usage, "model_dump"):
        data = usage.model_dump()
    else:
        data = vars(usage)

    prompt = int(data.get("prompt_tokens") or 0)
    completion = int(data.get("completion_tokens") or 0)
    total = int(data.get("total_tokens") or (prompt + completion))
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "cached_prompt_tokens": _cached_prompt_tokens(data),
        "cache_write_prompt_tokens": _cache_write_prompt_tokens(data),
    }


def _plain(value):
    """Recursively turn pydantic models / SimpleNamespaces inside a usage payload into dicts."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}

    if hasattr(value, "model_dump"):
        return _plain(value.model_dump())

    if hasattr(value, "__dict__"):
        return _plain(vars(value))

    return value


def _as_litellm_usage(usage) -> Usage:
    """Return the provider's usage as a litellm ``Usage``, keeping every field.

    Cache-write counts and their 5m/1h split live in provider-specific fields
    that ``_usage_dict`` does not carry, so the price-map path hands litellm
    the original usage instead.
    """
    if isinstance(usage, Usage):
        return usage

    data = _plain(usage)
    return Usage(**data)


def _custom_prices(model_config: dict) -> dict | None:
    """Return the config's own token prices, or None when it does not set both base prices."""
    if (
        model_config.get("input_cost_per_token") is None
        or model_config.get("output_cost_per_token") is None
    ):
        return None

    return {key: model_config.get(key) for key in _PRICE_KEYS}


def _usage_cost_usd(model: str, usage) -> float:
    """Best-effort USD cost for the provider's raw usage from litellm's price map.

    litellm is fed the provider's original ``usage`` (Usage / dict /
    SimpleNamespace) so cache reads and cache writes (including the 5m/1h
    split) are priced at their own rates. ``model`` must be the real
    ``provider/model`` string, NOT the Router's synthetic hash model name —
    litellm's price map only recognizes real model identifiers. Unmapped or
    self-hosted models raise inside litellm; swallowed to 0.0 since cost is a
    display-only value, never billing truth.
    """
    try:
        prompt_cost, completion_cost = litellm.cost_per_token(
            model=model,
            usage_object=_as_litellm_usage(usage),
        )
        return prompt_cost + completion_cost

    except Exception as error:
        logger.debug("cost lookup failed model={} error={}", model, error)
        return 0.0


def _synthetic_call_id() -> str:
    """Id for a tool call the provider sent without one."""
    return f"call_{uuid.uuid4().hex[:8]}"


def _usage_chunk(usage, model: str, custom_prices: dict | None = None) -> LLMChunk:
    usage_data = _usage_dict(usage)
    usage_data["total_cost_usd"] = (
        _usage_cost_usd(model, usage)
        if custom_prices is None
        else custom_price_cost(usage_data, custom_prices)
    )
    logger.debug("litellm usage={}", usage_data)
    return LLMChunk(usage=usage_data)


def _response_chunks(response, model: str, custom_prices: dict | None = None) -> list[LLMChunk]:
    """Split a non-streamed response into the chunks the stream path would yield."""
    chunks: list[LLMChunk] = []
    finish_reason = None

    # The Responses API bridge returns text and tool calls as separate choices.
    for choice in response.choices or []:
        message = choice.message
        finish_reason = choice.finish_reason or finish_reason

        if message.content:
            chunks.append(LLMChunk(delta_text=message.content))

        for tool_call in message.tool_calls or []:
            chunks.append(
                LLMChunk(
                    tool_call_fragment=ToolCallFragment(
                        id=tool_call.id or _synthetic_call_id(),
                        name=tool_call.function.name or "",
                        arguments_delta=tool_call.function.arguments or "",
                    )
                )
            )

    usage = getattr(response, "usage", None)

    if usage:
        chunks.append(_usage_chunk(usage, model, custom_prices))

    if finish_reason:
        logger.debug("litellm finish_reason={}", finish_reason)
        chunks.append(LLMChunk(finish_reason=finish_reason))

    return chunks


def _provider_of(model: str) -> str:
    # LiteLLM model names are "<provider>/<model>"; one without a provider is kept whole.
    return model.partition("/")[0]


def _kwargs_for_acompletion(model_config: dict) -> dict:
    """Strip Router-owned and runtime keys from model_config before forwarding."""
    return {k: v for k, v in model_config.items() if k not in _STRIPPED_MODEL_CONFIG_KEYS}


def _default_max_retries() -> int:
    import settings

    return settings.AGENT_DEFAULT_MAX_RETRIES


class LiteLLMClient(LLMClient):
    """``LLMClient`` implementation that routes calls through ``litellm.Router``.

    ``retry`` and ``pool`` may be injected for testing; ``None`` means resolve
    the process-singleton at call time so construction is cheap.
    """

    def __init__(
        self,
        retry: RetryPolicy | None = None,
        pool: RouterPool | None = None,
    ) -> None:
        self._retry = retry
        self._pool = pool

    def chat(
        self,
        messages: list[dict],
        tools: list,
        model_config: dict,
        *,
        stream: bool,
        runtime_config: dict | None = None,
    ) -> AsyncIterator[LLMChunk]:
        """Return an async generator of normalized ``LLMChunk`` objects."""
        return _bench_llm_span(
            self._chat(messages, tools, model_config, runtime_config, stream),
            model_config.get("model"),
        )

    async def _chat(
        self,
        messages: list[dict],
        tools: list,
        model_config: dict,
        runtime_config: dict | None,
        stream: bool,
    ) -> AsyncIterator[LLMChunk]:
        litellm_tools = (
            [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters_schema,
                    },
                }
                for tool in tools
            ]
            if tools
            else None
        )

        runtime_config = runtime_config or {}
        runtime_max_retries = runtime_config.get("max_retry_limit")
        rpm = runtime_config.get("max_rpm")

        pool = self._pool or get_router_pool()
        router = await pool.get(model=model_config["model"], model_config=model_config, rpm=rpm)
        synthetic_model = router.model_list[0]["model_name"]

        retry = self._retry or RetryPolicy(max_retries=_default_max_retries())

        if runtime_max_retries is not None and runtime_max_retries != retry.max_retries:
            retry = retry.with_max_retries(runtime_max_retries)

        extra_kwargs = _kwargs_for_acompletion(model_config)
        custom_prices = _custom_prices(model_config)

        if stream:
            extra_kwargs["stream_options"] = {"include_usage": True}

        provider = _provider_of(model_config["model"])

        async def _call():
            LLM_CALL_ATTEMPTS.labels(provider=provider).inc()
            return await router.acompletion(
                model=synthetic_model,
                messages=messages,
                stream=stream,
                tools=litellm_tools,
                _skip_mcp_handler=True,  # agent handles MCP itself; don't import litellm.proxy stack
                **extra_kwargs,
            )

        _model = model_config.get("model")
        _synthetic = synthetic_model
        _msg_count = len(messages)
        _tool_count = len(litellm_tools or [])
        logger.opt(lazy=True).debug(
            "litellm request model={} synthetic={} stream={} messages={} tools={} kwargs={}",
            lambda: _model,
            lambda: _synthetic,
            lambda: stream,
            lambda: _msg_count,
            lambda: _tool_count,
            lambda: redact(extra_kwargs),
        )
        started_at = time.monotonic()
        try:
            response = await retry.aretry(_call)
        except Exception:
            LLM_CALLS.labels(provider=provider, outcome="error").inc()
            raise
        finally:
            LLM_CALL_DURATION.labels(provider=provider).observe(time.monotonic() - started_at)
        LLM_CALLS.labels(provider=provider, outcome="ok").inc()

        if not stream:
            for chunk in _response_chunks(response, model_config["model"], custom_prices):
                yield chunk
            return

        # No caller streams yet (the agent loop uses stream=False); kept for the STREAM-mode chat runner.
        tc_map: dict[int, dict] = {}

        async for chunk in response:
            usage = getattr(chunk, "usage", None)

            if usage:
                yield _usage_chunk(usage, model_config["model"], custom_prices)

            choices = chunk.choices or []

            if not choices:
                continue

            choice = choices[0]
            delta = choice.delta
            finish = choice.finish_reason

            if delta.content:
                yield LLMChunk(delta_text=delta.content)

            for tc in delta.tool_calls or []:
                idx = tc.index

                if idx not in tc_map:
                    tc_map[idx] = {"id": tc.id or _synthetic_call_id(), "name": tc.function.name}

                seeded = tc_map[idx]

                yield LLMChunk(
                    tool_call_fragment=ToolCallFragment(
                        id=tc.id or seeded["id"],
                        name=tc.function.name or seeded["name"] or "",
                        arguments_delta=tc.function.arguments or "",
                    )
                )

            if finish:
                logger.debug("litellm finish_reason={}", finish)
                yield LLMChunk(finish_reason=finish)
