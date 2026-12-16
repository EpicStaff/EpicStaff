"""
Shared task-execution helper: runs one prompt through ``AgentLoop`` and
applies structured-output enforcement if the task declares an
``output_schema``.

Extracted from ``SingleTaskRunner`` so ``ListOfTasksRunner`` can reuse the
exact same enforcer/loop/enforce sequencing for each task in its list
without duplicating the branching logic.
"""

from __future__ import annotations

import json

from app.constants import FAILURE_STOP_REASONS, REFUSAL_STOP_REASONS
from app.emitters.base import Emitter
from app.exceptions import LoopFailedError
from app.loop.context import AgentContext
from app.loop.result import LoopResult
from app.loop.stop_policy import MaxIterAndNoToolCalls
from app.output.enforcer import EnforcementResult, StructuredOutputEnforcer
from app.output.schema import add_usage, as_object_schema
from app.output.validation_worker import validate_output
from app.runners.deps import RunnerDependencies
from app.tools.registry import ToolRegistry
from shared.models.agent_service import AgentSpec, StopReason, TokenUsage


def _default_max_iter() -> int:
    import settings

    return settings.AGENT_DEFAULT_MAX_ITER


def _schema_max_retries() -> int:
    import settings

    return settings.AGENT_SCHEMA_MAX_RETRIES


def _schema_validation_timeout_s() -> float:
    import settings

    return settings.AGENT_SCHEMA_VALIDATION_TIMEOUT


async def _schema_valid_final_text(
    final_text: str | None, output_schema: dict, validation_timeout_s: float
) -> object | None:
    try:
        candidate = json.loads(final_text or "")
    except json.JSONDecodeError:
        return None

    outcome = await validate_output(candidate, output_schema, timeout_s=validation_timeout_s)
    return outcome.parsed if outcome.ok else None


def _with_enforcement(result: LoopResult, enforcement: EnforcementResult) -> LoopResult:
    update = {
        "token_usage": add_usage(result.token_usage, enforcement.token_usage),
        "iterations": result.iterations + enforcement.iterations,
        "tool_invocations": result.tool_invocations + enforcement.tool_invocations,
    }
    if enforcement.refused_stop_reason is not None:
        return result.model_copy(update={**update, "stop_reason": enforcement.refused_stop_reason})
    # Only a loop that ended on its own counts as a clean finish. A loop cut off by a
    # limit keeps that reason: the schema-shaped answer was forced out of unfinished work.
    return result.model_copy(
        update={
            **update,
            "final_text": json.dumps(enforcement.parsed),
            "structured_output": enforcement.parsed,
            "stop_reason": (
                StopReason.SCHEMA_SATISFIED.value
                if result.stop_reason == StopReason.COMPLETED.value
                else result.stop_reason
            ),
        }
    )


async def run_task_through_loop(
    deps: RunnerDependencies,
    agent: AgentSpec,
    context: AgentContext,
    tools: ToolRegistry,
    output_schema: dict | None,
    emitter: Emitter,
    *,
    max_iter_fn=_default_max_iter,
    schema_max_retries_fn=_schema_max_retries,
) -> LoopResult:
    """Run ``context`` through ``deps.loop``, enforcing ``output_schema`` if given.

    If ``output_schema`` is set, its shape is validated upfront via
    ``as_object_schema`` before any LLM call — an unrecognizable schema
    (non-dict, or missing a top-level "type") raises
    ``InvalidOutputSchemaError`` immediately instead of burning loop
    iterations first.

    Mirrors the original inline logic in ``SingleTaskRunner.execute``:
    - if there is an ``output_schema`` and no tools, skip the plain loop and
      go straight to the enforcer (which drives its own single-turn loop
      calls internally).
    - otherwise run the plain loop first; if it fails (a stop_reason in
      ``FAILURE_STOP_REASONS``) while an ``output_schema`` was requested,
      raise ``LoopFailedError`` without ever invoking the enforcer.
    - a run the spend ledger refused (a stop_reason in ``REFUSAL_STOP_REASONS``),
      in the plain loop or during enforcement, returns with that stop_reason and
      no structured output; it is never retried.
    - if an ``output_schema`` was requested and the plain loop succeeded,
      use its final text as-is when it is JSON that already matches the
      schema (unless the loop hit max_iter); otherwise enforce it and fold
      the enforcer's usage into the plain loop's result.
    - with an ``output_schema``, the final text and structured output are the
      schema-valid answer (the loop's own, or the enforcer's). The stop_reason
      becomes ``schema_satisfied`` only when the plain loop ended on its own
      (``completed``) or no plain loop ran; a loop cut off by a limit
      (``max_iter_reached``, ``max_tool_calls_reached``,
      ``max_consecutive_failures``) keeps its own stop_reason, so the caller can
      tell the work was not finished.

    ``max_iter_fn`` / ``schema_max_retries_fn`` are injected (defaulting to
    the module-level settings loaders) so callers can pass their own
    module-bound references, which keeps ``unittest.mock.patch`` targeting
    the calling runner's module working as expected.
    """
    max_iter = agent.max_iter or max_iter_fn()
    has_tools = bool(tools.tool_specs())
    schema_retries: int | None = None
    validation_timeout_s: float | None = None

    if output_schema:
        # Fail fast on an unrecognizable schema before any LLM call — the
        # plain loop below can run many iterations/tool calls before ever
        # reaching the enforcer, so this check must happen first.
        as_object_schema(output_schema)
        schema_retries = (
            agent.schema_max_retries
            if agent.schema_max_retries is not None
            else schema_max_retries_fn()
        )
        validation_timeout_s = _schema_validation_timeout_s()

    if output_schema and not has_tools:
        enforcer = StructuredOutputEnforcer(
            deps.loop, schema_retries, validation_timeout_s=validation_timeout_s
        )
        enforcement = await enforcer.enforce(context, output_schema, emitter)
        nothing_run = LoopResult(
            final_text=None,
            tool_invocations=0,
            iterations=0,
            stop_reason=StopReason.SCHEMA_SATISFIED.value,
        )
        return _with_enforcement(nothing_run, enforcement)

    stop = MaxIterAndNoToolCalls(max_iter)
    result = await deps.loop.run(context, tools, emitter, stop)

    if output_schema and result.stop_reason in FAILURE_STOP_REASONS:
        raise LoopFailedError(f"agent loop failed ({result.stop_reason})", result.failure)

    if output_schema and result.stop_reason not in REFUSAL_STOP_REASONS:
        # A loop cut off by max_iter keeps text written before its last tool results.
        parsed = None
        if result.stop_reason != StopReason.MAX_ITER_REACHED.value:
            parsed = await _schema_valid_final_text(
                result.final_text, output_schema, validation_timeout_s
            )

        if parsed is not None:
            enforcement = EnforcementResult(
                parsed=parsed, token_usage=TokenUsage(), iterations=0, tool_invocations=0
            )
        else:
            enforcer = StructuredOutputEnforcer(
                deps.loop, schema_retries, validation_timeout_s=validation_timeout_s
            )
            enforcement = await enforcer.enforce(context, output_schema, emitter)
        result = _with_enforcement(result, enforcement)

    return result
