from __future__ import annotations

import asyncio
import contextlib
import json
from collections import defaultdict
from collections.abc import AsyncIterator, Callable

import httpx
import litellm
from ai_models.models.llm_models import LLM_CONFIG_TIMEOUT_MAX_SECONDS
from src.shared.litellm_model_names import (
    litellm_call_model,
    litellm_generation_kwargs,
    litellm_routed_provider,
)
from src.shared.models import LLMConfigData, TokenUsage
from src.shared.spend import custom_price_cost
from utils.logger import logger

from .base import (
    BaseLLMClient,
    DoneEvent,
    LLMProviderError,
    LLMTimeoutError,
    StreamEvent,
    TokenEvent,
    ToolCallEvent,
    ToolSpec,
    UnsupportedLLMProviderError,
)

# litellm reports json_schema support for these providers, but their APIs reject it
# ("This response_format type is unavailable now") and only accept json_object.
JSON_OBJECT_ONLY_PROVIDERS = {"deepseek"}

# These providers reject any response_format in a request that also carries tools: Groq
# answers "json mode cannot be combined with tool/function calling" for models with native
# structured outputs, and litellm refuses its tool-call emulation for the others. Gemini
# answers "Function calling with a response mime type: 'application/json' is unsupported".
NO_RESPONSE_FORMAT_WITH_TOOLS_PROVIDERS = {"groq", "gemini"}

# How long to wait after the finish reason for the usage chunk, which comes last of its own.
# A provider that never sends one must not hold the reply open until the call's time limit.
USAGE_GRACE_SECONDS = 5


def _provider_error_from(exc: BaseException) -> tuple[str | None, str] | None:
    """Find the provider's own error (code, message) in an exception and its causes.

    litellm can fail while converting a provider error, e.g. Groq's `tool_use_failed`
    chunk becomes a ValueError raised inside litellm's `except` block, so the original
    error that carries the provider's `body` survives only in the exception chain.
    """
    pending: list[BaseException] = [exc]
    visited: set[int] = set()
    while pending:
        current = pending.pop(0)
        if id(current) in visited:
            continue
        visited.add(id(current))
        body = getattr(current, "body", None)
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            body = body["error"]
        if isinstance(body, dict) and body.get("message"):
            code = body.get("code")
            # One line, so a provider message cannot forge extra log lines.
            message = " ".join(str(body["message"]).split())
            return (str(code) if code else None), message
        pending.extend(
            linked
            for linked in (
                getattr(current, "original_exception", None),
                current.__cause__,
                current.__context__,
            )
            if isinstance(linked, BaseException)
        )
    return None


def _is_timeout(exc: BaseException) -> bool:
    """Tell whether an exception, or one in its chain, is a timeout.

    A read that times out mid-stream reaches us wrapped: litellm turns the
    `httpx.ReadTimeout` into an `APIConnectionError` inside a `MidStreamFallbackError`,
    so only the chain shows it was a timeout.
    """
    pending: list[BaseException] = [exc]
    visited: set[int] = set()
    while pending:
        current = pending.pop(0)
        if id(current) in visited:
            continue
        visited.add(id(current))
        if isinstance(current, TimeoutError | litellm.Timeout | httpx.TimeoutException):
            return True
        pending.extend(
            linked
            for linked in (
                getattr(current, "original_exception", None),
                current.__cause__,
                current.__context__,
            )
            if isinstance(linked, BaseException)
        )
    return False


_PRICE_FIELDS = {
    "input_cost_per_token",
    "output_cost_per_token",
    "cache_read_cost_per_token",
    "cache_write_cost_per_token",
}


def _cache_write_tokens(usage: litellm.Usage) -> int:
    # Anthropic's top-level count, else the OpenAI-style detail; both are in prompt_tokens.
    cache_write = getattr(usage, "cache_creation_input_tokens", None)
    if cache_write is None and usage.prompt_tokens_details is not None:
        # litellm deletes the attribute when the provider reports no cache writes.
        cache_write = getattr(usage.prompt_tokens_details, "cache_creation_tokens", None)
    return int(cache_write or 0)


class LiteLLMClient(BaseLLMClient):
    """Unified streaming + tool-calling client for all LiteLLM-supported providers.

    Replaces the former per-provider OpenAILLMClient and AnthropicLLMClient wrappers.
    Both of those classes already called litellm.acompletion internally; this class
    consolidates them into one.  Adding a new provider (Gemini, Mistral, Cohere,
    Bedrock, etc.) is now a config-row change — zero FA code change required.

    Model-string conventions (per LiteLLM docs):
      - OpenAI:           "<model-name>"          e.g. "gpt-4o"
      - Azure:            "azure/<deployment>"    e.g. "azure/gpt-4o-deployment"
      - Anthropic:        "anthropic/<model>"     e.g. "anthropic/claude-3-5-sonnet-20241022"
      - All others:       "<provider>/<model>"    e.g. "gemini/gemini-1.5-pro"

    Known limitation (unchanged from prior clients): LiteLLM's stream cancellation does
    not close the upstream HTTP connection to the LLM provider.  Our cancel-stream
    feature (Redis flag + DoneEvent(interrupted=True)) remains correct from the
    application's perspective, but the provider keeps generating tokens in the
    background.  This pre-existed Phase 5 — both prior clients exhibited the same
    behavior because they also used LiteLLM internally.  Tracked separately.
    """

    def __init__(
        self,
        config: LLMConfigData,
        *,
        provider_name: str | None,
        api_key: str | None,
        output_schema: dict | None = None,
    ) -> None:
        super().__init__(output_schema=output_schema)
        # The key is resolved by the caller; this class must not touch the ORM (see
        # get_llm_client).
        self._config = config.model_copy(update={"api_key": api_key})
        self._provider_name = (provider_name or "").lower().strip()
        # Validate and cache the model string eagerly so callers receive
        # UnsupportedLLMProviderError at construction time (fail-fast), not
        # lazily during the first stream_completion call.
        self._model = self._model_string()
        self._routed_provider = litellm_routed_provider(self._model)

    def _model_string(self) -> str:
        """Build the LiteLLM model string from the config's model and provider.

        Raises UnsupportedLLMProviderError when the model name is empty so callers
        receive a clear domain exception instead of a cryptic litellm error.
        """
        model_name = (self._config.model or "").strip()
        if not model_name:
            raise UnsupportedLLMProviderError("(empty model name)")

        return litellm_call_model(
            self._provider_name, model_name, self._config.connection.get("deployment_id")
        )

    def _build_tools(self, tools: list[ToolSpec]) -> list[dict] | None:
        if not tools:
            return None
        return [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.parameters,
                },
            }
            for spec in tools
        ]

    def _build_kwargs(self, messages: list[dict], tools: list[ToolSpec]) -> dict:
        config = self._config

        kwargs: dict = {
            "model": self._model,
            "messages": messages,
            "stream": True,
            # The usage arrives in a last chunk of its own, after the finish reason.
            "stream_options": {"include_usage": True},
            "drop_params": True,
        }

        # litellm sends OpenAI/Azure gpt-5.4+ calls that carry function tools to the
        # Responses API, which stores every response at the provider by default (Chat
        # Completions does not). Nothing here reuses stored responses, so opt out.
        if self._routed_provider in ("openai", "azure"):
            kwargs["store"] = False

        # Holds the resolved secrets: kwargs are never logged whole.
        kwargs.update(config.connection_kwargs())
        # Flow Assistant and CDT Explain expect a structured JSON reply; stop sequences
        # set on the config for agents could cut that reply short.
        kwargs.update(
            litellm_generation_kwargs(
                config,
                model=litellm_call_model(self._provider_name, config.model),
                exclude={"stop"},
            )
        )
        # Not litellm's own default: it and REQUEST_TIMEOUT have changed between versions.
        # httpx applies it to each read, so a provider that keeps sending keepalives never
        # hits it; stream_completion's time limit bounds the whole call.
        kwargs.setdefault("timeout", LLM_CONFIG_TIMEOUT_MAX_SECONDS)
        # Structured-output requests pass an output_schema, which becomes the
        # response_format sent to the model. The provider litellm routes to decides
        # the format: a google_ai row is called as gemini.
        if self._output_schema:
            if self._routed_provider in JSON_OBJECT_ONLY_PROVIDERS:
                kwargs["response_format"] = {"type": "json_object"}
                # json_object mode carries no schema, so the model only learns the
                # expected shape from the prompt.
                kwargs["messages"] = self._with_schema_instruction(messages)
            elif self._routed_provider in NO_RESPONSE_FORMAT_WITH_TOOLS_PROVIDERS and tools:
                # No response_format: the schema reaches the model only through the prompt,
                # and the reply is parsed leniently by the caller.
                kwargs["messages"] = self._with_schema_instruction(messages)
            else:
                kwargs["response_format"] = {
                    "type": "json_schema",
                    "json_schema": self._output_schema,
                }
        if config.extra_headers:
            kwargs["extra_headers"] = config.extra_headers

        tool_list = self._build_tools(tools)
        if tool_list:
            kwargs["tools"] = tool_list
            # Flow Assistant runs its own tool loop; without this flag litellm imports its proxy stack, which needs fastapi.
            kwargs["_skip_mcp_handler"] = True

        return kwargs

    def _with_schema_instruction(self, messages: list[dict]) -> list[dict]:
        return [
            {
                "role": "system",
                "content": (
                    "Write your final reply directly as the message content: a JSON object "
                    f"that matches this JSON schema: {json.dumps(self._output_schema['schema'])}. "
                    "Never send it as a tool or function call."
                ),
            },
            *messages,
        ]

    def _token_usage(self, usage: litellm.Usage) -> TokenUsage:
        """Return the call's token counts and USD cost, priced like the agent service prices them.

        The config's own prices when it sets both base prices, else litellm's price list; a
        model missing from that list costs 0.
        """
        details = usage.prompt_tokens_details
        token_usage = TokenUsage(
            prompt_tokens=usage.prompt_tokens or 0,
            completion_tokens=usage.completion_tokens or 0,
            total_tokens=usage.total_tokens or 0,
            cached_prompt_tokens=(details.cached_tokens if details else None)
            or getattr(usage, "cache_read_input_tokens", None)
            or 0,
            cache_write_prompt_tokens=_cache_write_tokens(usage),
        )
        prices = self._config.model_dump(include=_PRICE_FIELDS)
        if (
            prices["input_cost_per_token"] is not None
            and prices["output_cost_per_token"] is not None
        ):
            token_usage.total_cost_usd = custom_price_cost(token_usage.model_dump(), prices)
            return token_usage
        try:
            prompt_cost, completion_cost = litellm.cost_per_token(
                model=self._model, usage_object=usage
            )
        except Exception as error:
            # litellm raises for a model it has no price for: such a model counts as $0.
            logger.debug("No litellm price for model {}: {}", self._model, error)
            return token_usage
        token_usage.total_cost_usd = prompt_cost + completion_cost
        return token_usage

    async def _provider_chunks(self, kwargs: dict, deadline: Callable[[], float]) -> AsyncIterator:
        """Yield litellm's stream chunks, turning a provider failure into a domain error.

        Only the call and the fetching of the next chunk sit inside the `try`, so the
        caller's own chunk handling is never mistaken for a provider failure. The
        deadline wraps each of those awaits, not the whole loop: SSEMixin fetches every
        chunk of the Flow Assistant stream in a task of its own, and `asyncio.timeout_at`
        cancels only the task that entered it, so a timeout spanning a `yield` never fires.
        `deadline` is read before each await, so the caller can shorten it mid-stream.
        """
        response = None
        try:
            async with asyncio.timeout_at(deadline()):
                response = await litellm.acompletion(**kwargs)
            chunks = aiter(response)
            while True:
                try:
                    async with asyncio.timeout_at(deadline()):
                        chunk = await anext(chunks)
                except StopAsyncIteration:
                    return
                yield chunk
        except Exception as exc:
            provider = self._routed_provider or self._provider_name
            # The call's time limit, or the config's timeout, which litellm applies to each
            # read and reports as its own exception types, none a builtin TimeoutError.
            if _is_timeout(exc):
                if isinstance(exc, TimeoutError) and response is not None:
                    # litellm closes the stream on its own errors, not when our time limit
                    # cancels it. A failed close must not replace the timeout.
                    with contextlib.suppress(Exception):
                        await response.aclose()
                raise LLMTimeoutError(provider) from exc
            provider_error = _provider_error_from(exc)
            if provider_error is None:
                raise
            raise LLMProviderError(
                provider=provider,
                code=provider_error[0],
                message=provider_error[1],
            ) from exc

    async def stream_completion(
        self,
        messages: list[dict],
        tools: list[ToolSpec],
        *,
        time_limit_seconds: float | None = None,
    ) -> AsyncIterator[StreamEvent]:
        if time_limit_seconds is None:
            time_limit_seconds = LLM_CONFIG_TIMEOUT_MAX_SECONDS
        loop = asyncio.get_running_loop()
        deadline = loop.time() + time_limit_seconds
        kwargs = self._build_kwargs(messages, tools)
        logger.debug("LiteLLMClient calling model {}", kwargs.get("model"))

        # Accumulate tool-call chunks keyed by tool_call.index.
        # Each accumulator entry holds: {"id": str, "name": str, "args": str}
        tool_calls_accumulator: dict[int, dict] = defaultdict(
            lambda: {"id": "", "name": "", "args": ""}
        )

        # Track whether the model emitted any `delta.reasoning_content`
        # during this turn. Reasoning models (gpt-oss, o1, claude-thinking,
        # DeepSeek-R1) populate this; non-reasoning models leave it absent.
        reasoning_observed = False
        last_finish_reason: str | None = None
        token_usage: TokenUsage | None = None

        # Set once the finish reason arrived: from then on the stream is read only for the usage.
        awaiting_usage = False

        def current_deadline() -> float:
            # Read at each chunk: the grace period below shortens `deadline` mid-stream.
            return deadline

        try:
            async for chunk in self._provider_chunks(kwargs, current_deadline):
                usage = getattr(chunk, "usage", None)
                if usage:
                    token_usage = self._token_usage(usage)

                finish_reason = chunk.choices[0].finish_reason if chunk.choices else None
                if finish_reason:
                    last_finish_reason = finish_reason

                delta = chunk.choices[0].delta if chunk.choices else None
                if delta is not None:
                    # Silently consume reasoning tokens — never forwarded as TokenEvent
                    # (FE shows "status only" per design). Just record the fact;
                    # surfaced via DoneEvent at end-of-stream for the service gate.
                    if getattr(delta, "reasoning_content", None):
                        reasoning_observed = True

                    # Text token
                    if delta.content:
                        yield TokenEvent(content=delta.content)

                    # Tool call chunks — accumulate incrementally by index
                    if delta.tool_calls:
                        for tc in delta.tool_calls:
                            acc = tool_calls_accumulator[tc.index]
                            if tc.id:
                                acc["id"] = tc.id
                            if tc.function and tc.function.name:
                                acc["name"] = tc.function.name
                            if tc.function and tc.function.arguments:
                                acc["args"] += tc.function.arguments

                if last_finish_reason is not None:
                    if token_usage is not None:
                        break
                    if not awaiting_usage:
                        awaiting_usage = True
                        deadline = min(deadline, loop.time() + USAGE_GRACE_SECONDS)
        except LLMTimeoutError:
            # The reply is complete; only its usage is missing, so the call is not recorded.
            if not awaiting_usage:
                raise
            logger.warning("Model {} sent no usage after its finish reason", self._model)

        # Emit accumulated tool calls (if any) once the stream is done.
        for acc in tool_calls_accumulator.values():
            if acc["name"]:
                try:
                    args = json.loads(acc["args"]) if acc["args"] else {}
                except json.JSONDecodeError:
                    args = {"_raw": acc["args"]}
                yield ToolCallEvent(id=acc["id"], name=acc["name"], args=args)

        yield DoneEvent(
            reasoning_observed=reasoning_observed,
            finish_reason=last_finish_reason,
            usage=token_usage,
        )
