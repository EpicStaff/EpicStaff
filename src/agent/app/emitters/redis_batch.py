"""
RedisStreamBatchEmitter: publishes a single ``agent.result`` (or
``agent.error``) envelope to the run's own result
stream (``<prefix>:<correlation_id>``) only on ``on_final`` / ``on_error``.

This is the only ``Emitter`` implementation built in this plan; it is used
by all runners that declare ``emitter_mode = EmitterMode.BATCH``.
"""

from __future__ import annotations

from loguru import logger

from app.emitters.base import Emitter
from app.emitters.failure_details import loop_failure_detail, run_error_detail
from app.llm.client import LLMChunk
from app.logging_utils import format_exception_for_log, redact_payload, redact_value
from app.loop.result import LoopResult
from shared.bench_log import BENCH_LEVEL
from shared.models.agent_service import AgentRequest, ToolResult
from shared.redis_streams import RedisStreamClient, StreamEnvelope, agent_result_stream
from shared.secret_scrubber import compile_scrubber

_RESULT_PASSTHROUGH_KEYS = {
    "tool_invocations",
    "iterations",
    "stop_reason",
    "token_usage",
    "warnings",  # service-authored advisory templates; never tenant free text
}

_TASK_PASSTHROUGH_KEYS = {
    "name",
    "order",
    "iterations",
    "tool_invocations",
    "stop_reason",
    "token_usage",
}


def _mask_payload_for_logging(payload: dict) -> dict:
    """Mask a result payload for logging: only counters, stop reasons, task names, and
    service-authored warnings pass through.

    Everything else — ``final_text``, ``structured_output``, ``error`` (which can echo
    prompt content through ``str(exception)``), and any field added to the envelope
    later — is digested. ``tasks`` is recursed into with its own allowlist.

    Returns a masked copy; the original payload is not mutated.
    """
    tasks = payload.get("tasks")
    without_tasks = {key: value for key, value in payload.items() if key != "tasks"}

    masked = redact_payload(without_tasks, passthrough=_RESULT_PASSTHROUGH_KEYS)
    masked["tasks"] = (
        [redact_payload(task, passthrough=_TASK_PASSTHROUGH_KEYS) for task in tasks]
        if isinstance(tasks, list)
        else redact_value(tasks)
    )

    return masked


class RedisStreamBatchEmitter(Emitter):
    """Publishes one result envelope per ``AgentLoop`` run; mid-run events are dropped.

    Collaborators:
    - ``RedisStreamClient`` — publishes each envelope to the per-run stream
      derived from ``correlation_id`` and refreshes that stream's TTL, so a
      stream crew never deletes (crash, timeout) still expires.
    - ``StreamEnvelope`` — wraps the payload with type and correlation_id.

    Invariant: ``on_final`` and ``on_error`` each publish exactly one
    message to the per-run stream; they must not both be called for the same
    run.

    The secrets the run opened (``register_secret``) are masked out of
    ``agent.error``, which the session shows, but never out of
    ``agent.result``: that is flow data the next nodes consume.
    ``self._scrub_secrets`` is compiled once per newly registered value, not
    per publish.
    """

    def __init__(
        self,
        client: RedisStreamClient,
        result_stream_prefix: str,
        correlation_id: str,
        result_stream_ttl_s: int,
    ) -> None:
        self._client = client
        self._result_stream = agent_result_stream(result_stream_prefix, correlation_id)
        self._result_stream_ttl_s = result_stream_ttl_s
        self._correlation_id = correlation_id
        self._warnings: list[str] = []
        self._secret_values: set[str] = set()
        self._scrub_secrets = compile_scrubber(values=())

    def register_secret(self, value: str) -> None:
        """Mask ``value`` out of every envelope this run publishes from now on,
        except ``agent.result``."""
        if not value or value in self._secret_values:
            return
        self._secret_values.add(value)
        self._scrub_secrets = compile_scrubber(values=self._secret_values)

    def _without_secrets(self, value):
        """Return ``value`` with the registered secrets masked in every string, dict
        keys excepted."""
        if isinstance(value, dict):
            return {key: self._without_secrets(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._without_secrets(item) for item in value]
        if isinstance(value, str):
            return self._scrub_secrets(value)
        return value

    async def _publish(self, envelope: StreamEnvelope) -> None:
        await self._client.publish(
            self._result_stream,
            envelope.to_fields(),
            maxlen=None,
            ttl_s=self._result_stream_ttl_s,
        )

    async def on_start(self, request: AgentRequest) -> None:
        """Log the start of a run; nothing is published yet."""
        logger.debug("emitter on_start correlation_id={}", self._correlation_id)

    async def on_chunk(self, chunk: LLMChunk) -> None:
        pass

    async def on_tool_call(self, call: object) -> None:
        pass

    async def on_tool_result(self, result: ToolResult) -> None:
        pass

    async def on_warning(self, message: str) -> None:
        """Buffer an advisory warning; deduplicate identical messages."""
        if message not in self._warnings:
            self._warnings.append(message)
        logger.debug(
            "emitter on_warning correlation_id={} message={}",
            self._correlation_id,
            message,
        )

    async def on_final(self, result: LoopResult) -> None:
        """Publish a single ``agent.result`` envelope containing the loop summary."""
        error = loop_failure_detail(result.failure) if result.failure is not None else None
        envelope = StreamEnvelope(
            type="agent.result",
            correlation_id=self._correlation_id,
            payload={
                "final_text": result.final_text,
                "structured_output": result.structured_output,
                "tool_invocations": result.tool_invocations,
                "iterations": result.iterations,
                "stop_reason": result.stop_reason,
                "token_usage": result.token_usage.model_dump(),
                "error": error.model_dump() if error is not None else None,
                "warnings": self._warnings,
                "tasks": (
                    [task.model_dump() for task in result.tasks]
                    if result.tasks is not None
                    else None
                ),
            },
        )
        _corr_id = self._correlation_id
        logger.opt(lazy=True).debug(
            "agent.result correlation_id={} payload={}",
            lambda: _corr_id,
            lambda: _mask_payload_for_logging(envelope.payload),
        )
        await self._publish(envelope)
        logger.log(
            BENCH_LEVEL,
            "bench {checkpoint}",
            checkpoint="result_published",
            correlation_id=self._correlation_id,
            ok=True,
        )
        logger.info("published agent.result correlation_id={}", self._correlation_id)

    async def on_error(self, error: Exception) -> None:
        """Publish a single ``agent.error`` envelope carrying a user-safe ``{code, detail}``.

        A failed loop run sends why it failed; any other failure sends the generic
        "The agent failed." The exception's own text is only logged. The registered
        secrets are masked in the payload too.
        """
        envelope = StreamEnvelope(
            type="agent.error",
            correlation_id=self._correlation_id,
            payload=self._without_secrets(
                {"error": run_error_detail(error).model_dump(), "warnings": self._warnings}
            ),
        )
        await self._publish(envelope)
        logger.log(
            BENCH_LEVEL,
            "bench {checkpoint}",
            checkpoint="result_published",
            correlation_id=self._correlation_id,
            ok=False,
        )
        logger.error(
            "published agent.error correlation_id={} error={}",
            self._correlation_id,
            format_exception_for_log(error),
        )
