"""
RedisStreamToolEventEmitter: extends ``RedisStreamBatchEmitter`` with live
``agent.tool_call`` / ``agent.tool_result`` (and task, knowledge-search,
``agent.llm_fallback``, ``agent.llm_request`` and ``agent.llm_reply``) envelopes
published to the run's own result stream as they happen. The terminal
``agent.result`` payload is still owned by the parent.

``agent.llm_request`` (each model call: its model, settings and new prompt
messages) and ``agent.llm_reply`` (each model reply) are for the session audit
trail only: crew writes them to the audit and never to the session messages.

Live envelopes are best-effort: a publish failure is logged and swallowed so
an auxiliary streaming failure never aborts the run.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from time import monotonic
from typing import TYPE_CHECKING

from loguru import logger

from app.emitters.redis_batch import RedisStreamBatchEmitter
from app.llm.client import LLMChunk
from app.logging_utils import format_exception_for_log, redact, redact_secrets_in_text
from app.usage import TokenUsageAccumulator
from shared.knowledge.target import KnowledgeSearchTarget
from shared.models.agent_service import ToolResult
from shared.models.ai_providers import LLMData
from shared.models.knowledge_new import FoundChunk, SearchUsage
from shared.redis_streams import RedisStreamClient, StreamEnvelope

if TYPE_CHECKING:
    # Annotation only: app.loop imports the emitters, so a runtime import would be circular.
    from app.loop.result import LoopResult

LIVE_ARGUMENTS_MAX_CHARS = 2000
LIVE_CONTENT_MAX_CHARS = 2000
# Larger than LIVE_CONTENT_MAX_CHARS: a system prompt holds the agent's full
# instructions and a knowledge attachment, the very text the audit exists to keep.
# Counted in UTF-8 bytes, not characters: the auditor indexes ``details`` as a
# ``flat_object``, which makes every string value (prefixed by its key path) one
# Lucene term, and a term over 32,766 bytes rejects the whole audit event. A
# character cap would let a Cyrillic or CJK prompt cross that limit; 32,000 bytes
# leaves the rest for the key path.
AUDIT_MESSAGE_MAX_BYTES = 32_000


def _truncate(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False

    return text[:max_chars], True


def _truncate_utf8(text: str, max_bytes: int) -> tuple[str, bool]:
    # surrogatepass: a lone surrogate from parsed JSON must not raise; "ignore" on
    # decode drops it and a character the cut split in half.
    encoded = text.encode("utf-8", errors="surrogatepass")
    if len(encoded) <= max_bytes:
        return text, False

    return encoded[:max_bytes].decode("utf-8", errors="ignore"), True


def _scrub_string_values(value, scrub_secrets: Callable[[str], str]):
    if isinstance(value, dict):
        return {key: _scrub_string_values(item, scrub_secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub_string_values(item, scrub_secrets) for item in value]
    if not isinstance(value, str):
        return value

    # A string can hold JSON of its own (a request body): it is masked by key like the
    # arguments themselves, since as text a nested object under a sensitive key would
    # keep its contents.
    if value.lstrip()[:1] in ("{", "["):
        try:
            nested = json.loads(value)
        except ValueError:
            nested = None
        if isinstance(nested, (dict, list)):
            return json.dumps(
                _scrub_string_values(redact(nested), scrub_secrets), ensure_ascii=False
            )

    # By value first: a name rule stops at characters like `&` or `;`, and would leave
    # the rest of a secret holding one where the value no longer matches.
    return redact_secrets_in_text(scrub_secrets(value))


def _mask_sensitive_arguments(arguments: str, scrub_secrets: Callable[[str], str]) -> str:
    # Values under sensitive key names are masked, then, in the remaining string
    # values, the secrets this run opened (`scrub_secrets`, found by value) and the
    # ones named in the text (`?api_key=…`, `Authorization: Bearer …`). Walked rather
    # than matched on the serialized JSON, where a match could eat the backslash of an
    # escaped quote and break the JSON.
    # Masking goes by name, so arguments that are not a JSON object or array are
    # hidden: their raw text can carry a secret under a key no rule can see, and the
    # tool never runs on unparseable arguments, whose tool_result already says why.
    # Any other failure (a RecursionError on absurdly nested input) hides them too:
    # masking must never abort the run nor fall back to the raw text.
    if not arguments:
        return arguments

    try:
        parsed = json.loads(arguments)
        if isinstance(parsed, (dict, list)):
            return json.dumps(
                _scrub_string_values(redact(parsed), scrub_secrets), ensure_ascii=False
            )
    except ValueError:
        pass
    except Exception:
        return f"<hidden: could not be masked, {len(arguments)} characters>"

    return f"<hidden: not a JSON object or array, {len(arguments)} characters>"


class RedisStreamToolEventEmitter(RedisStreamBatchEmitter):
    """Publishes live tool-call/tool-result events before the batch result.

    ``on_start``, ``on_warning``, ``on_final``, and ``on_error`` inherit the
    batch behavior unchanged; the other hooks publish live envelopes.

    Collaborators:
    - ``self._call_names`` — maps a tool-call id to its tool name so the
      later ``agent.tool_result`` envelope (whose ``ToolResult`` carries no
      name) can still report which tool produced it.
    - ``self._call_started_at`` — maps a tool-call id to the monotonic time
      ``on_tool_call`` finished with it, for the result's ``duration_ms``.
      ``AgentLoop`` runs a call's tool between the two hooks.
    - ``self._unreported_knowledge_call`` — the knowledge call whose search has
      not reached ``on_knowledge_search`` yet, with the task it ran under; its
      ``agent.tool_call`` is held back until then. ``on_knowledge_search``
      carries no call id, so this single slot relies on ``AgentLoop`` running
      tools one at a time. If tools ever run concurrently, the call id has to
      be passed through to ``on_knowledge_search``: a dict keyed by call id
      alone would not say which call a search belongs to.

    The secrets this run opened (``register_secret``, held by the batch
    emitter) are masked by value (``[REDACTED]``) out of every string of every
    live envelope, in ``_publish_live``. Text that gets truncated is scrubbed
    before the cut as well, so a value crossing it leaves no visible prefix.
    Only this run's: the emitter is built per request, so concurrent runs never
    share them.
    """

    def __init__(
        self,
        client: RedisStreamClient,
        result_stream_prefix: str,
        correlation_id: str,
        result_stream_ttl_s: int,
    ) -> None:
        super().__init__(client, result_stream_prefix, correlation_id, result_stream_ttl_s)
        self._call_names: dict[str, str] = {}
        self._call_started_at: dict[str, float] = {}
        self._unreported_knowledge_call: tuple[dict, dict | None] | None = None
        self._current_task: dict | None = None
        self._usage = TokenUsageAccumulator()
        self._knowledge_tools: set[str] = set()

    def _scrub_and_truncate(self, text: str, max_chars: int) -> tuple[str, bool]:
        return _truncate(self._scrub_secrets(text), max_chars)

    def _masked_audit_content(self, content) -> str:
        # By value first, then by name, like tool-call arguments.
        if isinstance(content, str):
            return redact_secrets_in_text(self._scrub_secrets(content))

        # A list of content parts (text, image) becomes JSON text, masked by key like
        # tool-call arguments. Serializing can fail only on absurd input (a
        # RecursionError on deep nesting); the audit hook must not raise, so hide it.
        try:
            serialized = json.dumps(content, ensure_ascii=False, default=str)
        except Exception:
            return f"<hidden: could not be serialized, {type(content).__name__}>"
        return _mask_sensitive_arguments(serialized, self._scrub_secrets)

    def _masked_audit_settings(self, settings: dict) -> dict | str:
        # Masking can fail on absurd input (a RecursionError on a string of deeply nested
        # JSON); the audit hook must not raise, so hide the settings.
        try:
            return _scrub_string_values(redact(settings), self._scrub_secrets)
        except Exception:
            return "<hidden: could not be masked>"

    def _audit_message(self, message: dict) -> dict:
        # Masked before the cut, so a secret crossing it leaves no prefix. Tool-call
        # arguments get the audit cap, not the live one: the structured `answer` call
        # carries the task's whole reply.
        audit_message: dict = {"role": message.get("role")}
        truncated = False
        content = message.get("content")
        if content is not None:
            audit_message["content"], truncated = _truncate_utf8(
                self._masked_audit_content(content), AUDIT_MESSAGE_MAX_BYTES
            )
        tool_calls = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            arguments, arguments_truncated = _truncate_utf8(
                _mask_sensitive_arguments(function.get("arguments") or "", self._scrub_secrets),
                AUDIT_MESSAGE_MAX_BYTES,
            )
            truncated = truncated or arguments_truncated
            tool_calls.append(
                {
                    "id": call.get("id"),
                    "type": call.get("type"),
                    "function": {"name": function.get("name"), "arguments": arguments},
                }
            )
        if tool_calls:
            audit_message["tool_calls"] = tool_calls
        audit_message["truncated"] = truncated
        return audit_message

    async def _publish_live(self, event_type: str, payload: dict) -> None:
        envelope = StreamEnvelope(
            type=event_type,
            correlation_id=self._correlation_id,
            payload=self._without_secrets(payload),
        )

        try:
            await self._publish(envelope)
        except Exception as error:
            logger.warning(
                "failed to publish live {} correlation_id={} error={}",
                event_type,
                self._correlation_id,
                format_exception_for_log(error),
            )

    async def on_task_start(self, task_name: str, task_order: int) -> None:
        """Record the currently running task so live tool events can carry it,
        and publish a live ``agent.task_start`` envelope."""
        self._current_task = {"name": task_name, "order": task_order}
        await self._publish_live("agent.task_start", {"task": self._current_task})

    async def on_task_finish(self, task_name: str, task_order: int, result: LoopResult) -> None:
        """Publish a live ``agent.task_finish`` envelope carrying the task's
        own result, then clear the current-task label and reset the live
        token-usage delta so it doesn't bleed into the next task."""
        message, truncated = self._scrub_and_truncate(
            result.final_text or "", LIVE_CONTENT_MAX_CHARS
        )
        await self._publish_live(
            "agent.task_finish",
            {
                "task": {"name": task_name, "order": task_order},
                "message": message,
                "truncated": truncated,
                "token_usage": result.token_usage.model_dump(),
                "iterations": result.iterations,
                "tool_invocations": result.tool_invocations,
                "stop_reason": result.stop_reason,
            },
        )
        self._usage.consume_delta()
        self._current_task = None

    async def on_chunk(self, chunk: LLMChunk) -> None:
        """Accumulate token usage for the next live event's delta."""
        if chunk.usage:
            self._usage.add(chunk.usage)

    async def _publish_tool_call(self, call: dict, task: dict | None) -> None:
        arguments, truncated = _truncate(
            _mask_sensitive_arguments(call.get("arguments", ""), self._scrub_secrets),
            LIVE_ARGUMENTS_MAX_CHARS,
        )
        await self._publish_live(
            "agent.tool_call",
            {
                "id": call.get("id"),
                "name": call.get("name"),
                "arguments": arguments,
                "truncated": truncated,
                "token_usage": self._usage.consume_delta(),
                "task": task,
            },
        )

    async def on_tool_call(self, call: dict) -> None:
        """Publish a live ``agent.tool_call`` envelope.

        JSON arguments reach the envelope with the values under sensitive key
        names masked (``redact``), and in the remaining string values the
        secrets this run registered (``register_secret``) and the ones named in
        the text (``redact_secrets_in_text``) masked; anything else is replaced
        by a placeholder. The tool and the LLM still get the arguments as they
        are. Masked before truncation, which would leave JSON unparseable.

        Held back for knowledge tools — ``agent.knowledge_search`` carries
        the richer payload instead, and the live-publish path is skipped
        so ``self._usage`` keeps the delta for the next event. Published
        later only if the search never reports (see ``on_tool_result``).
        """
        call_id = call.get("id")
        name = call.get("name")
        self._call_names[call_id] = name

        if name in self._knowledge_tools:
            self._unreported_knowledge_call = (call, self._current_task)
            self._call_started_at[call_id] = monotonic()
            return

        await self._publish_tool_call(call, self._current_task)
        # Taken after the publish, so the call's duration leaves out the stream round trip.
        self._call_started_at[call_id] = monotonic()

    async def on_tool_result(self, result: ToolResult) -> None:
        """Publish a live ``agent.tool_result`` envelope.

        ``duration_ms`` is the whole milliseconds since ``on_tool_call`` ran
        for the same id, or None when it never did. The secrets this run
        registered are masked out of ``content`` before it is truncated, so a
        value cut at the limit leaves no prefix of itself; the LLM still gets
        the content as it is.

        Suppressed for a knowledge tool whose search reached
        ``on_knowledge_search``. One that never did (cut off by the tool
        timeout, invalid arguments, refused before it ran) gets its held-back
        ``agent.tool_call`` and then this envelope, or the session would show
        neither its query nor why it failed.
        """
        name = self._call_names.get(result.tool_call_id)
        started_at = self._call_started_at.pop(result.tool_call_id, None)
        duration_ms = None if started_at is None else round((monotonic() - started_at) * 1000)

        if name in self._knowledge_tools:
            pending = self._unreported_knowledge_call
            if pending is None or pending[0].get("id") != result.tool_call_id:
                return
            self._unreported_knowledge_call = None
            await self._publish_tool_call(*pending)

        content, truncated = self._scrub_and_truncate(result.content, LIVE_CONTENT_MAX_CHARS)
        await self._publish_live(
            "agent.tool_result",
            {
                "tool_call_id": result.tool_call_id,
                "name": name,
                "content": content,
                "is_error": result.is_error,
                "truncated": truncated,
                "duration_ms": duration_ms,
                "token_usage": self._usage.consume_delta(),
                "task": self._current_task,
            },
        )

    async def on_llm_fallback(
        self, primary: LLMData, fallback: LLMData, error: BaseException
    ) -> None:
        """Publish a live ``agent.llm_fallback`` envelope.

        Carries the error class name only: provider error text can echo request data.
        """
        await self._publish_live(
            "agent.llm_fallback",
            {
                "task": self._current_task,
                "primary": {
                    "config_name": primary.config.custom_name,
                    "model": primary.config.model,
                },
                "fallback": {
                    "config_name": fallback.config.custom_name,
                    "model": fallback.config.model,
                },
                "error_type": type(error).__name__,
            },
        )

    async def on_llm_request(
        self, messages: list[dict], llm_call: int, llm: LLMData, settings: dict
    ) -> None:
        """Publish a live ``agent.llm_request`` envelope: model, settings, new prompt messages.

        ``llm_call`` pairs the request with the ``agent.llm_reply`` that answers it.
        ``settings`` are masked like ``on_tool_call``'s arguments. ``model`` is the
        configured name, never litellm's call string, which can hold a deployment id.
        Each message's ``content`` is masked (the secrets this run registered, by
        value, then the ones named in the text; a list of content parts is first
        serialized to JSON text and masked by key as well) and then cut at
        ``AUDIT_MESSAGE_MAX_BYTES`` UTF-8 bytes, with ``truncated`` saying whether it
        was. The LLM still gets the messages and settings as they are. Leaves the
        token-usage delta to the next tool or task event.
        """
        await self._publish_live(
            "agent.llm_request",
            {
                "task": self._current_task,
                "llm_call": llm_call,
                "provider": llm.provider,
                "model": llm.config.model,
                "settings": self._masked_audit_settings(settings),
                "messages": [self._audit_message(message) for message in messages],
            },
        )

    async def on_llm_reply(self, message: dict, llm_call: int) -> None:
        """Publish a live ``agent.llm_reply`` envelope with one model reply.

        ``content`` is masked and cut like ``on_llm_request``'s; the arguments of
        each tool call are masked like ``on_tool_call``'s but cut at
        ``AUDIT_MESSAGE_MAX_BYTES`` UTF-8 bytes, not the live
        ``LIVE_ARGUMENTS_MAX_CHARS``: a structured ``answer`` call is the task's
        reply itself. ``truncated`` is true when any of them was cut.
        """
        await self._publish_live(
            "agent.llm_reply",
            {
                "task": self._current_task,
                "llm_call": llm_call,
                "message": self._audit_message(message),
            },
        )

    def register_knowledge_tool(self, name: str) -> None:
        """Record ``name`` as a knowledge-search tool whose live tool-call/
        tool-result envelopes are suppressed in favour of
        ``agent.knowledge_search`` (the tool-result only when that search was
        reported — see ``on_tool_result``)."""
        self._knowledge_tools.add(name)

    async def on_knowledge_search(
        self,
        target: KnowledgeSearchTarget,
        query: str,
        result: list[FoundChunk] | str,
        error: str | None = None,
        usage: SearchUsage | None = None,
        duration_ms: int | None = None,
    ) -> None:
        """Publish a live ``agent.knowledge_search`` envelope carrying the
        structured knowledge response (crew parity with ``extracted_chunks``),
        whether the search succeeded or failed.

        Naive search yields chunks; graph search yields a synthesised
        ``answer`` string. Metadata is reconstructed from ``target``/``query``
        since knowledge_new's REST response carries only ``result``. On
        failure ``result`` is an empty list and ``error`` carries the message;
        the ``error`` key is otherwise omitted. ``duration_ms`` is how long
        the knowledge service call took."""
        chunks = result if isinstance(result, list) else []
        payload = {
            "collection_id": target.collection_id,
            "rag_id": target.rag_id,
            "rag_type": target.rag_type,
            "retrieved_chunks": len(chunks),
            # Masked like the tool call's arguments, which a reported search replaces.
            # By value first, as in the arguments: a name rule can stop inside a secret.
            "knowledge_query": redact_secrets_in_text(self._scrub_secrets(query)),
            "rag_search_config": target.search_config.model_dump(),
            "chunks": [chunk.model_dump() for chunk in chunks],
            "answer": result if isinstance(result, str) else None,
            # Not in the agent loop's usage: crew forwards this envelope as an
            # `extracted_chunks` message whose top-level `token_usage` the session adds up.
            "token_usage": usage.to_token_usage() if usage is not None else {},
            "duration_ms": duration_ms,
        }

        # A plain string on purpose, unlike a failed `agent.result`'s `{code, detail}`:
        # this is the live event of one search the agent can recover from, not the
        # run's failure.
        if error is not None:
            payload["error"] = error

        await self._publish_live("agent.knowledge_search", payload)
        # Only once the publish is over: a search the tool timeout cancels mid-publish
        # still gets its tool_result shown.
        self._unreported_knowledge_call = None
