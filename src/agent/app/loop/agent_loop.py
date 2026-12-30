"""
AgentLoop ABC and DefaultAgentLoop: single-agent tool-use cycle.

``AgentLoop`` is the only component in the architecture that speaks to
``LLMClient``, accumulates tool calls across chunks, dispatches to
``ToolRegistry``, and checks ``StopPolicy``.  It is deliberately ignorant of
``RunType``; runners decide *how many* times to invoke it.

``DefaultAgentLoop`` is the canonical concrete implementation: one
non-streamed LLM call per iteration (no consumer reads token deltas), tool
errors fed back as ``ToolResult(is_error=True)`` so the model can recover,
wall-clock limit enforced via ``asyncio.wait_for``.
"""

from __future__ import annotations

import asyncio
import json
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

import litellm
import redis.asyncio as aioredis
from foundation.cryptographer import AbstractCryptographer, CryptographerError
from loguru import logger

from app.emitters.base import Emitter
from app.exceptions import FallbackLLMFailedError, RunCancelled, SecretDecryptionError
from app.llm.client import LLMChunk, LLMClient
from app.llm.failure_kinds import classify_llm_failure, failure_cause
from app.llm.router_pool import CONNECTION_KEY
from app.logging_utils import format_exception_for_log, redact_messages, redact_value
from app.loop.context import AgentContext
from app.loop.result import LlmSecretReference, LoopCallFailed, LoopResult, LoopTimedOut
from app.loop.stop_policy import StopPolicy
from app.secret_decryption import decrypt_header_markers
from app.tools.registry import ToolRegistry
from app.usage import TokenUsageAccumulator
from shared.litellm_environment_references import EnvironmentReferenceError
from shared.litellm_model_names import (
    litellm_call_model,
    litellm_generation_kwargs,
    litellm_model_capability,
    litellm_routed_provider,
)
from shared.llm_fallback_triggers import FALLBACK_TRIGGERS
from shared.models.agent_service import StopReason, ToolResult
from shared.models.ai_providers import LLMConfigData, LLMData
from shared.spend import SpendLimitReached, SpendSource, TokenBudgetReached, acheck, arecord
from shared.untrusted_content import wrap_untrusted_tool_result

# litellm sends OpenAI/Azure gpt-5.4+ calls that carry function tools to the Responses
# API, which stores every response at the provider by default (Chat Completions does
# not). Nothing here reuses stored responses, so storage is always opted out.
_STORE_OPT_OUT_PROVIDERS = frozenset({"openai", "azure"})

# Already reported by `Emitter.on_llm_reply` and `Emitter.on_tool_result`.
_ROLES_NOT_IN_LLM_REQUEST = frozenset({"assistant", "tool"})

# Custom token prices: LiteLLMClient reads them to cost the usage, then strips them
# before the provider call.
_PRICING_FIELDS = (
    "input_cost_per_token",
    "output_cost_per_token",
    "cache_read_cost_per_token",
    "cache_write_cost_per_token",
)

# extra_headers are left out whole: any header can carry a credential, under any name.
_MODEL_CONFIG_KEYS_NOT_IN_LLM_REQUEST = frozenset(
    {"model", CONNECTION_KEY, "extra_headers", *_PRICING_FIELDS}
)


async def _raise_if_cancelled(context: AgentContext) -> None:
    if await context.is_cancelled():
        raise RunCancelled


def _model_str(context: AgentContext) -> str:
    """Return the fully-qualified model string used by litellm (e.g. 'groq/openai/gpt-oss-120b')."""
    llm = context.active_llm
    return litellm_call_model(
        llm.provider, llm.config.model, llm.config.connection.get("deployment_id")
    )


def _llm_name(llm: LLMData) -> str:
    return llm.config.custom_name or llm.config.model


def _call_failure(error: Exception, context: AgentContext) -> LoopCallFailed:
    secret = (
        LlmSecretReference(config_name=error.config_name, field_name=error.field_name)
        if isinstance(error, SecretDecryptionError)
        else None
    )
    cause = failure_cause(error)
    environment_reference = cause if isinstance(cause, EnvironmentReferenceError) else None
    return LoopCallFailed(
        kind=classify_llm_failure(error),
        # After a switch, active_llm is the fallback: the model that failed last.
        model_name=context.active_llm.config.model,
        secret=secret,
        setting_name=environment_reference.argument_name if environment_reference else None,
        environment_reference_prefix=(
            environment_reference.prefix if environment_reference else None
        ),
    )


def _safe_context_window(model_str: str) -> int | None:
    """Return max input tokens for model_str, or None if unavailable."""
    try:
        info = litellm.get_model_info(model_str)
        return info.get("max_input_tokens") or info.get("max_tokens")
    except Exception:
        return None


def _open_sealed_extra_headers(
    extra_headers: dict[str, str],
    llm_name: str,
    cryptographer: AbstractCryptographer,
    register_secret: Callable[[str], None],
) -> dict[str, str]:
    """Return ``extra_headers`` with their transport-sealed secret markers opened.

    Raises:
        SecretDecryptionError: A sealed value does not open with the transport key.
    """
    try:
        return decrypt_header_markers(extra_headers, cryptographer, register_secret=register_secret)
    except CryptographerError:
        raise SecretDecryptionError(llm_name, "extra_headers") from None


def _open_sealed_connection(
    llm_config: LLMConfigData,
    llm_name: str,
    cryptographer: AbstractCryptographer,
    register_secret: Callable[[str], None],
) -> dict[str, str]:
    """Return ``llm_config.connection_kwargs()`` with its transport-sealed values opened.

    The main secret (``api_key``) arrives sealed whole; ``connection`` fields carry
    ``epicstaff_secret(<ciphertext>)`` markers, as ``extra_headers`` do.

    Raises:
        SecretDecryptionError: A sealed value does not open with the transport key.
    """
    opened: dict = {}
    # An empty api_key means no key, as it did before keys were sealed.
    if llm_config.api_key:
        try:
            opened["api_key"] = cryptographer.decrypt(llm_config.api_key)
        except CryptographerError:
            raise SecretDecryptionError(llm_name, "api_key") from None
        register_secret(opened["api_key"])
    if llm_config.connection:
        try:
            opened["connection"] = decrypt_header_markers(
                llm_config.connection, cryptographer, register_secret=register_secret
            )
        except CryptographerError:
            raise SecretDecryptionError(llm_name, "connection") from None
    return llm_config.model_copy(update=opened).connection_kwargs()


def _build_model_config(
    context: AgentContext,
    cryptographer: AbstractCryptographer,
    register_secret: Callable[[str], None],
) -> dict:
    """Build the litellm-compatible model_config dict from the active LLM spec.

    Prefixes ``model`` with ``provider/`` when the provider name is not
    already present in the model string (e.g. ``openai/gpt-4o`` vs a model
    that already carries a provider prefix like ``azure/gpt-4o``).

    The only place the agent's own LLM secrets are decrypted: ``api_key`` and the
    ``extra_headers`` and ``connection`` secret markers arrive sealed with the transport
    key and leave here as plaintext. The ``LLMData`` itself keeps the sealed values.
    Each opened value is also handed to ``register_secret`` (the run's
    ``Emitter.register_secret``), which keeps it out of the live tool events.

    Raises:
        SecretDecryptionError: The api_key or an extra_headers or connection marker
            cannot be decrypted.
    """
    llm_config = context.active_llm.config
    model = _model_str(context)
    model_identity = litellm_call_model(context.active_llm.provider, llm_config.model)
    provider = litellm_routed_provider(model)
    config = {
        **litellm_generation_kwargs(llm_config, model=model_identity),
        "model": model,
        # RouterPool puts these on the Router deployment; LiteLLMClient never sends them
        # as call kwargs. They hold the decrypted secrets.
        CONNECTION_KEY: _open_sealed_connection(
            llm_config, _llm_name(context.active_llm), cryptographer, register_secret
        ),
    }
    if llm_config.extra_headers is not None:
        config["extra_headers"] = _open_sealed_extra_headers(
            llm_config.extra_headers, _llm_name(context.active_llm), cryptographer, register_secret
        )
    for field_name in _PRICING_FIELDS:
        value = getattr(llm_config, field_name)
        if value is not None:
            config[field_name] = value

    if provider in _STORE_OPT_OUT_PROVIDERS:
        config["store"] = False

    if context.tool_choice is not None:
        config["tool_choice"] = context.tool_choice
        # litellm rejects a forced choice (a named tool or "required") for models that refuse one.
        if (
            context.tool_choice not in ("auto", "none")
            and litellm_model_capability(model_identity, "supports_forced_tool_use") is False
        ):
            config["tool_choice"] = "auto"

    return config


class AgentLoop(ABC):
    """Abstract single-agent tool-use cycle.

    One ``run`` call corresponds to one full LLM conversation turn that may
    span multiple iterations (each iteration: call LLM → process chunks →
    execute tools → repeat until ``StopPolicy`` says stop).

    Collaborators: ``AgentContext`` (mutable conversation state),
    ``ToolRegistry`` (tool dispatch), ``Emitter`` (streaming hooks),
    ``StopPolicy`` (termination condition).
    """

    @abstractmethod
    async def run(
        self,
        context: AgentContext,
        tools: ToolRegistry,
        emitter: Emitter,
        stop: StopPolicy,
    ) -> LoopResult:
        """Execute the tool-use cycle and return a summary result."""
        ...


@dataclass
class _RunState:
    """Mutable accumulator for in-progress loop statistics.

    Held outside ``_run_inner`` so a timeout can still return whatever
    progress was made before the cancellation point.
    """

    iterations: int = 0
    tool_invocations: int = 0
    final_text: str | None = None
    usage: TokenUsageAccumulator = field(default_factory=TokenUsageAccumulator)
    context_warned: bool = False
    consecutive_failures: int = 0


class DefaultAgentLoop(AgentLoop):
    """Canonical single-agent tool-use loop.

    Drives one LLM conversation turn: read chunks, accumulate tool calls,
    dispatch tools, feed results back, repeat until ``StopPolicy`` says stop.

    Tool errors (raises, JSON parse failures, unknown names) are coalesced into
    ``ToolResult(is_error=True)`` and fed back to the LLM — they never abort
    the loop.  LLM-level exceptions and wall-clock limit exhaustion terminate
    the loop and return a partial ``LoopResult``.

    With ``redis`` set, every LLM call is first checked against the session's token
    budget and the organisation's spend limits (``shared.spend.acheck``) and its usage is added to the session total right
    after it (``shared.spend.arecord``). A refused call ends the loop with
    ``TOKEN_BUDGET_REACHED`` or ``SPEND_LIMIT_REACHED`` and never reaches the fallback LLM.
    """

    def __init__(
        self,
        llm: LLMClient,
        cryptographer: AbstractCryptographer,
        context_warning_ratio: float | None = None,
        *,
        redis: aioredis.Redis | None = None,
    ) -> None:
        self._llm = llm
        self._cryptographer = cryptographer
        self._context_warning_ratio = context_warning_ratio
        self._redis = redis

    async def run(
        self,
        context: AgentContext,
        tools: ToolRegistry,
        emitter: Emitter,
        stop: StopPolicy,
    ) -> LoopResult:
        """Enforce the wall-clock limit and delegate to ``_run_inner``."""
        state = _RunState()
        time_limit = context.agent.max_execution_time

        try:
            if time_limit is None:
                return await self._run_inner(context, tools, emitter, stop, state)

            # Only here is a TimeoutError the wall-clock limit; without a limit it is an
            # ordinary failure, handled below.
            try:
                return await asyncio.wait_for(
                    self._run_inner(context, tools, emitter, stop, state),
                    timeout=time_limit,
                )
            except TimeoutError:
                logger.warning(
                    "loop timeout correlation_id={} iterations={}",
                    context.correlation_id,
                    state.iterations,
                )
                return LoopResult(
                    stop_reason=StopReason.TIMEOUT.value,
                    final_text=state.final_text,
                    tool_invocations=state.tool_invocations,
                    iterations=state.iterations,
                    token_usage=state.usage.to_token_usage(),
                    failure=LoopTimedOut(agent_name=context.agent.name, time_limit_s=time_limit),
                )

        except (TokenBudgetReached, SpendLimitReached) as refusal:
            stop_reason = (
                StopReason.TOKEN_BUDGET_REACHED
                if isinstance(refusal, TokenBudgetReached)
                else StopReason.SPEND_LIMIT_REACHED
            )
            logger.info(
                "loop {} correlation_id={} iterations={}",
                stop_reason.value,
                context.correlation_id,
                state.iterations,
            )
            return LoopResult(
                stop_reason=stop_reason.value,
                final_text=state.final_text,
                tool_invocations=state.tool_invocations,
                iterations=state.iterations,
                token_usage=state.usage.to_token_usage(),
            )

        except Exception as error:
            logger.error(
                "loop llm_error correlation_id={} error={}",
                context.correlation_id,
                format_exception_for_log(error),
            )
            return LoopResult(
                stop_reason=StopReason.LLM_ERROR.value,
                final_text=state.final_text,
                tool_invocations=state.tool_invocations,
                iterations=state.iterations,
                token_usage=state.usage.to_token_usage(),
                failure=_call_failure(error, context),
            )

    async def _run_inner(
        self,
        context: AgentContext,
        tools: ToolRegistry,
        emitter: Emitter,
        stop: StopPolicy,
        state: _RunState,
    ) -> LoopResult:
        """Core iteration loop — no timeout handling, no exception swallowing."""
        ratio = self._context_warning_ratio
        context_warning_enabled = bool(ratio and ratio > 0)
        model_str = _model_str(context)
        context_window = _safe_context_window(model_str) if context_warning_enabled else None

        while True:
            _iter = state.iterations
            _corr_id = context.correlation_id
            _msg_count = len(context.messages)
            # loguru calls each lambda synchronously within this statement, before the
            # next loop iteration reassigns these locals, so the late-binding closure
            # B023 warns about never happens in practice.
            logger.opt(lazy=True).debug(
                "loop iter={} correlation_id={} sending {} messages={}",
                lambda: _iter,  # noqa: B023
                lambda: _corr_id,  # noqa: B023
                lambda: _msg_count,  # noqa: B023
                lambda: redact_messages(context.messages),
            )

            text_buf = ""
            tool_buf: dict[str, dict] = {}
            chunks: list[LLMChunk] = []
            prompt_tokens = 0

            await _raise_if_cancelled(context)
            async for chunk in self._chat(
                context,
                emitter,
                tools=tools.tool_specs(),
                model_config=_build_model_config(
                    context, self._cryptographer, emitter.register_secret
                ),
            ):
                await emitter.on_chunk(chunk)
                chunks.append(chunk)

                if chunk.delta_text:
                    text_buf += chunk.delta_text

                if chunk.tool_call_fragment:
                    fragment = chunk.tool_call_fragment
                    entry = tool_buf.setdefault(fragment.id, {"name": fragment.name, "args": ""})
                    entry["args"] += fragment.arguments_delta

                if chunk.usage:
                    await self._add_usage(context, state, chunk.usage)
                    prompt_tokens = int(chunk.usage.get("prompt_tokens", 0))

            if _model_str(context) != model_str:
                model_str = _model_str(context)
                context_window = (
                    _safe_context_window(model_str) if context_warning_enabled else None
                )

            # Provider-reported input size; avoids re-tokenising the history each iteration.
            if (
                context_window
                and not state.context_warned
                and prompt_tokens >= ratio * context_window
            ):
                await emitter.on_warning(
                    f"input context >= {int(ratio * 100)}% of model context window "
                    f"({context_window} tokens) for '{model_str}'; approaching limit"
                )
                state.context_warned = True

            # Only append the assistant message when there is content to record.
            # An iteration with neither text nor tool calls still counts toward
            # the iteration limit; StopPolicy will terminate naturally.
            if text_buf or tool_buf:
                assistant_message: dict = {"role": "assistant"}

                if text_buf:
                    assistant_message["content"] = text_buf
                    state.final_text = text_buf

                if tool_buf:
                    assistant_message["tool_calls"] = [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": entry["name"],
                                "arguments": entry["args"],
                            },
                        }
                        for call_id, entry in tool_buf.items()
                    ]

                context.append_message(assistant_message)
                await emitter.on_llm_reply(assistant_message, context.llm_call_count)
                logger.debug(
                    "assistant text_len={} tool_calls={}",
                    len(text_buf),
                    [e["name"] for e in tool_buf.values()],
                )

            complete_calls = [
                (call_id, entry["name"], entry["args"]) for call_id, entry in tool_buf.items()
            ]

            max_tool_calls = context.agent.max_tool_calls
            max_failures = context.agent.max_consecutive_failures
            failure_limit_hit = False
            budget_exhausted = False

            for call_id, name, args_str in complete_calls:
                await _raise_if_cancelled(context)
                await emitter.on_tool_call({"id": call_id, "name": name, "arguments": args_str})
                logger.opt(lazy=True).debug(
                    "tool call id={} name={} args={}",
                    lambda: call_id,  # noqa: B023
                    lambda: name,  # noqa: B023
                    lambda: redact_value(args_str),  # noqa: B023
                )

                if failure_limit_hit:
                    result = ToolResult(
                        tool_call_id=call_id,
                        content="Tool call not executed: consecutive tool failure limit reached.",
                        is_error=True,
                    )

                elif max_tool_calls is not None and state.tool_invocations >= max_tool_calls:
                    budget_exhausted = True
                    result = ToolResult(
                        tool_call_id=call_id,
                        content=(
                            f"Tool call budget exhausted: at most {max_tool_calls} tool "
                            "call(s) may be executed for this task; this call was not executed."
                        ),
                        is_error=True,
                    )

                else:
                    result = await self._execute_tool(
                        tools,
                        call_id,
                        name,
                        args_str,
                        timeout=context.agent.tool_timeout,
                    )
                    state.tool_invocations += 1

                    if result.is_error:
                        state.consecutive_failures += 1

                    else:
                        state.consecutive_failures = 0

                    if max_failures is not None and state.consecutive_failures >= max_failures:
                        failure_limit_hit = True

                logger.opt(lazy=True).debug(
                    "tool result id={} is_error={} content={}",
                    lambda: call_id,  # noqa: B023
                    lambda: result.is_error,  # noqa: B023
                    lambda: redact_value(result.content),  # noqa: B023
                )
                await emitter.on_tool_result(result)
                # Every result, whatever its executor or origin (timeout, budget or
                # failure-limit rejection), reaches the LLM enveloped; the emitter above
                # was given the raw result.
                context.append_message(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": wrap_untrusted_tool_result(result.content),
                    }
                )

            state.iterations += 1

            if failure_limit_hit:
                assert max_failures is not None
                return await self._finalize_without_tools(
                    context,
                    emitter,
                    state,
                    reason=(
                        f"Tool execution has been stopped because {max_failures} consecutive "
                        "tool calls failed. Do not attempt any further tool calls. "
                        "Summarize what you tried, what failed and why, and give the "
                        "best answer you can from the information gathered so far."
                    ),
                    stop_reason=StopReason.MAX_CONSECUTIVE_FAILURES.value,
                )

            if budget_exhausted:
                assert max_tool_calls is not None
                return await self._finalize_without_tools(
                    context,
                    emitter,
                    state,
                    reason=(
                        f"Tool execution has been stopped because the budget of "
                        f"{max_tool_calls} tool calls for this task is exhausted. "
                        "Do not attempt any further tool calls. Summarize what you "
                        "found and give the best answer you can from what you have."
                    ),
                    stop_reason=StopReason.MAX_TOOL_CALLS_REACHED.value,
                )

            decision = stop.should_stop(state.iterations, chunks, complete_calls)
            logger.debug(
                "stop decision correlation_id={} stop={} reason={}",
                context.correlation_id,
                decision.stop,
                decision.reason,
            )

            if decision.stop:
                return LoopResult(
                    final_text=state.final_text,
                    tool_invocations=state.tool_invocations,
                    iterations=state.iterations,
                    stop_reason=decision.reason,
                    token_usage=state.usage.to_token_usage(),
                )

    async def _chat(
        self,
        context: AgentContext,
        emitter: Emitter,
        *,
        tools: list,
        model_config: dict,
    ) -> AsyncIterator[LLMChunk]:
        """Call the active LLM; on a ``FALLBACK_TRIGGERS`` error switch to the fallback LLM.

        The switch happens once and sticks for the rest of ``context``.  Any other
        error, or a trigger error with no fallback configured, escapes unchanged.
        Counts the call in ``context.llm_call_count`` once, a fallback retry
        included, and reports each request sent, the retry's too, under that number.

        Raises:
            TokenBudgetReached: The session's token budget refuses the call.
            SpendLimitReached: The organisation's spend limit refuses the call.
            FallbackLLMFailedError: The fallback LLM failed too.
        """
        # Before the primary call and outside its error handling, so a refusal never
        # switches to the fallback LLM.
        await self._check_spend(context)
        context.llm_call_count += 1
        await self._report_llm_request(context, emitter, model_config)
        yielded = False

        try:
            async for chunk in self._call_llm(context, tools, model_config):
                yielded = True
                yield chunk
            return

        except FALLBACK_TRIGGERS as error:
            # stream=False: errors arrive before the first chunk, so nothing partial was emitted.
            if yielded or context.on_fallback or context.agent.fallback_llm is None:
                raise

            primary_error = error

        await _raise_if_cancelled(context)
        primary = context.active_llm
        context.switch_to_fallback()
        logger.warning(
            "primary llm failed, switching to fallback correlation_id={} error={}",
            context.correlation_id,
            format_exception_for_log(primary_error),
        )
        await emitter.on_llm_fallback(primary, context.active_llm, primary_error)

        fallback_config = _build_model_config(context, self._cryptographer, emitter.register_secret)

        if "tool_choice" not in model_config:
            fallback_config.pop("tool_choice", None)

        await self._report_llm_request(context, emitter, fallback_config)

        try:
            async for chunk in self._call_llm(context, tools, fallback_config):
                yield chunk

        except Exception as fallback_error:
            raise FallbackLLMFailedError(
                f'Primary LLM "{_llm_name(primary)}" failed with {type(primary_error).__name__}; '
                f'fallback LLM "{_llm_name(context.active_llm)}" failed with '
                f"{type(fallback_error).__name__}."
            ) from fallback_error

    async def _report_llm_request(
        self, context: AgentContext, emitter: Emitter, model_config: dict
    ) -> None:
        # After the spend check, so a refused call reports no request that never reached
        # the model. A fallback retry finds no new messages, so no prompt is reported twice.
        new_messages = context.messages[context.reported_message_count :]
        context.reported_message_count = len(context.messages)
        prompt_messages = [
            message
            for message in new_messages
            if message.get("role") not in _ROLES_NOT_IN_LLM_REQUEST
        ]
        settings = {
            name: value
            for name, value in model_config.items()
            if name not in _MODEL_CONFIG_KEYS_NOT_IN_LLM_REQUEST
        }
        await emitter.on_llm_request(
            prompt_messages, context.llm_call_count, context.active_llm, settings
        )

    async def _check_spend(self, context: AgentContext) -> None:
        if self._redis is None:
            return
        await acheck(
            self._redis,
            org_id=context.org_id,
            session_id=context.session_id,
            token_budget=context.token_budget,
        )

    async def _add_usage(self, context: AgentContext, state: _RunState, usage: dict) -> None:
        """Add one LLM call's usage to the run's totals and to the session's spend ledger."""
        state.usage.add(usage)
        if self._redis is None:
            return
        call_usage = TokenUsageAccumulator()
        call_usage.add(usage)
        await arecord(
            self._redis,
            org_id=context.org_id,
            usage=call_usage.to_token_usage(),
            source=SpendSource.AGENT,
            session_id=context.session_id,
        )

    def _call_llm(
        self, context: AgentContext, tools: list, model_config: dict
    ) -> AsyncIterator[LLMChunk]:
        return self._llm.chat(
            messages=context.messages,
            tools=tools,
            model_config=model_config,
            stream=False,
            runtime_config={
                "max_retry_limit": context.agent.max_retry_limit,
                "max_rpm": context.agent.max_rpm,
            },
        )

    async def _execute_tool(
        self,
        tools: ToolRegistry,
        call_id: str,
        name: str,
        args_str: str,
        timeout: float | None = None,
    ) -> ToolResult:
        """Coalesce all tool-execution failure modes into ``ToolResult(is_error=True)``.

        Raises:
            SpendLimitReached: The tool's provider call was refused at the spend limit.
        """
        try:
            args = json.loads(args_str) if args_str else {}

        except json.JSONDecodeError as error:
            return ToolResult(
                tool_call_id=call_id,
                content=f"Invalid JSON arguments: {error}",
                is_error=True,
            )

        try:
            if timeout is None:
                result = await tools.execute(name, args)

            else:
                result = await asyncio.wait_for(tools.execute(name, args), timeout=timeout)

            if result.tool_call_id != call_id:
                result = result.model_copy(update={"tool_call_id": call_id})

            return result

        except KeyError:
            return ToolResult(tool_call_id=call_id, content=f"Unknown tool: {name}", is_error=True)

        except TimeoutError:
            return ToolResult(
                tool_call_id=call_id,
                content=f"Tool '{name}' timed out after {timeout}s",
                is_error=True,
            )

        except SpendLimitReached:
            # A tool's own provider call refused at the spend limit ends the run, like the
            # loop's own LLM call does; the model gets no result to retry.
            raise

        except Exception as error:
            return ToolResult(
                tool_call_id=call_id,
                content=f"Tool '{name}' raised: {error}",
                is_error=True,
            )

    async def _finalize_without_tools(
        self,
        context: AgentContext,
        emitter: Emitter,
        state: _RunState,
        *,
        reason: str,
        stop_reason: str,
    ) -> LoopResult:
        """Ask the model to summarize progress after tool execution is cut off.

        Runs one final LLM call with no tools available so the model
        cannot attempt further tool calls; the result is a graceful stop, not
        a failure. Used both when the consecutive-failure limit trips and when
        the run-wide tool-call budget is exhausted.
        """
        context.append_message({"role": "user", "content": reason})

        model_config = _build_model_config(context, self._cryptographer, emitter.register_secret)
        model_config.pop("tool_choice", None)

        text_buf = ""

        await _raise_if_cancelled(context)
        async for chunk in self._chat(context, emitter, tools=[], model_config=model_config):
            await emitter.on_chunk(chunk)

            if chunk.delta_text:
                text_buf += chunk.delta_text

            if chunk.usage:
                await self._add_usage(context, state, chunk.usage)

        if text_buf:
            assistant_message = {"role": "assistant", "content": text_buf}
            context.append_message(assistant_message)
            await emitter.on_llm_reply(assistant_message, context.llm_call_count)
            state.final_text = text_buf

        state.iterations += 1

        return LoopResult(
            final_text=state.final_text,
            tool_invocations=state.tool_invocations,
            iterations=state.iterations,
            stop_reason=stop_reason,
            token_usage=state.usage.to_token_usage(),
        )
