from __future__ import annotations

from dataclasses import dataclass

from loguru import logger

from app.constants import FAILURE_STOP_REASONS, REFUSAL_STOP_REASONS
from app.exceptions import LoopFailedError, SchemaValidationError
from app.logging_utils import redact_value
from app.loop.agent_loop import AgentLoop
from app.loop.stop_policy import MaxIterAndNoToolCalls
from app.output.schema import ValidationOutcome, add_usage
from app.output.validation_worker import validate_output
from app.tools.registry import ToolRegistry
from app.tools.system_tools.structured_output import ANSWER_TOOL, build_answer_tool
from shared.models.agent_service import TokenUsage

_ANSWER_INSTRUCTION = f"Call {ANSWER_TOOL} with your final answer matching the required schema."
_ANSWER_TOOL_NOT_CALLED = f"You must call {ANSWER_TOOL}. {_ANSWER_INSTRUCTION}"
_RESULT_ARGUMENT_MISSING = (
    f'Put your answer in the "result" argument of {ANSWER_TOOL}. {_ANSWER_INSTRUCTION}'
)


@dataclass(frozen=True)
class EnforcementResult:
    """Outcome of ``StructuredOutputEnforcer.enforce()``.

    Carries the parsed answer plus the token usage, iterations, and tool
    invocations accumulated across every retry attempt the enforcer drove
    internally, so callers can fold them into the final ``LoopResult``.

    ``refused_stop_reason`` is set, and ``parsed`` is ``None``, when the spend
    ledger refused an LLM call: enforcement ended without an answer.
    """

    parsed: dict | None
    token_usage: TokenUsage
    iterations: int
    tool_invocations: int
    refused_stop_reason: str | None = None


class StructuredOutputEnforcer:
    def __init__(self, loop: AgentLoop, max_retries: int, *, validation_timeout_s: float) -> None:
        self._loop = loop
        self._max_retries = max_retries
        self._validation_timeout_s = validation_timeout_s

    async def enforce(self, context, output_schema: dict, emitter) -> EnforcementResult:
        usage = TokenUsage()
        iterations = 0
        tool_invocations = 0
        corrective = _ANSWER_INSTRUCTION

        for attempt in range(self._max_retries + 1):
            spec, capture, wrapped = build_answer_tool(output_schema)
            registry = ToolRegistry(unknown_tool_executor=capture.reject_field_called_as_tool)
            registry.register(spec, capture)
            context.tool_choice = {
                "type": "function",
                "function": {"name": ANSWER_TOOL},
            }
            context.append_message({"role": "user", "content": corrective})

            result = await self._loop.run(
                context, registry, emitter, MaxIterAndNoToolCalls(max_iter=1)
            )
            usage = add_usage(usage, result.token_usage)
            iterations += result.iterations
            tool_invocations += result.tool_invocations

            if result.stop_reason in FAILURE_STOP_REASONS:
                context.tool_choice = None
                raise LoopFailedError(
                    f"agent loop failed ({result.stop_reason}) during schema enforcement",
                    result.failure,
                )

            if result.stop_reason in REFUSAL_STOP_REASONS:
                # Every retry would be refused too; the refusal ends the run.
                context.tool_choice = None
                return EnforcementResult(
                    parsed=None,
                    token_usage=usage,
                    iterations=iterations,
                    tool_invocations=tool_invocations,
                    refused_stop_reason=result.stop_reason,
                )

            if capture.args is None:
                logger.debug(
                    "schema_enforce attempt={} correlation_id={} capture=None",
                    attempt,
                    context.correlation_id,
                )

                if capture.fields_called_as_tools:
                    corrective = (
                        f"You called {', '.join(capture.fields_called_as_tools)} as tools, "
                        f"but they are fields of the {ANSWER_TOOL} arguments, not tools. "
                        f"Call {ANSWER_TOOL} once, with all fields in its arguments, "
                        "matching the required schema."
                    )

                else:
                    corrective = _ANSWER_TOOL_NOT_CALLED

                continue

            if wrapped and not (isinstance(capture.args, dict) and "result" in capture.args):
                # A missing "result" is not a null answer, even where the schema allows null.
                logger.debug(
                    "schema_enforce attempt={} correlation_id={} result=missing",
                    attempt,
                    context.correlation_id,
                )
                corrective = _RESULT_ARGUMENT_MISSING
                continue

            candidate = capture.args["result"] if wrapped else capture.args
            outcome: ValidationOutcome = await validate_output(
                candidate, output_schema, timeout_s=self._validation_timeout_s
            )

            if outcome.ok:
                logger.debug(
                    "schema_enforce attempt={} correlation_id={} ok=True repaired={}",
                    attempt,
                    context.correlation_id,
                    outcome.repaired,
                )
                context.tool_choice = None
                return EnforcementResult(
                    parsed=outcome.parsed,
                    token_usage=usage,
                    iterations=iterations,
                    tool_invocations=tool_invocations,
                )

            logger.opt(lazy=True).debug(
                "schema_enforce attempt={} correlation_id={} ok=False error={}",
                lambda attempt=attempt: attempt,
                lambda: context.correlation_id,
                lambda error=outcome.error: redact_value(error),
            )
            corrective = (
                f"Your answer did not match the schema: {outcome.error}. "
                "Call submit_final_answer again with corrected arguments."
            )

        context.tool_choice = None
        raise SchemaValidationError(
            f"output did not satisfy schema after {self._max_retries} retries"
        )
