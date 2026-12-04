from __future__ import annotations

from loguru import logger

from app.emitters.base import Emitter
from app.enums import EmitterMode, RunType
from app.exceptions import AgentServiceError
from app.logging_utils import format_exception_for_log, redact_messages, redact_value
from app.loop.context import CancellationCheck
from app.prompt.single_task import SingleTaskPromptBuilder
from app.runners.base import Runner
from app.runners.task_execution import (
    _default_max_iter,
    _schema_max_retries,
    run_task_through_loop,
)
from shared.models.agent_service import AgentRequest


def _describe_output_schema(output_schema: object) -> list[str] | str:
    """Name the schema's top-level properties for logging, without trusting its shape.

    `output_schema` is unvalidated JSON off the wire, so `properties` may be absent,
    null or anything else, and the schema itself may not be a dict. A log line must
    never be what fails the request, so every unexpected shape degrades to a digest or
    an empty list instead of raising.
    """
    if not isinstance(output_schema, dict):
        return redact_value(output_schema)

    properties = output_schema.get("properties")
    if not isinstance(properties, dict):
        return []

    return sorted(properties)


class SingleTaskRunner(Runner):
    """Canonical Controller for RunType.SINGLE_TASK: resolve -> build prompt -> run loop -> emit.

    Sole owner of the emitter lifecycle (on_start -> on_final | on_error).
    """

    run_type = RunType.SINGLE_TASK
    emitter_mode = EmitterMode.TOOL_EVENTS
    _prompt_builder = SingleTaskPromptBuilder()

    async def execute(
        self,
        request: AgentRequest,
        emitter: Emitter,
        *,
        is_cancelled: CancellationCheck,
    ) -> None:
        await emitter.on_start(request)

        try:
            agent = self._select_agent(request)
            logger.info(
                "single_task start correlation_id={} agent_id={}",
                request.correlation_id,
                agent.id,
            )
            logger.debug(
                "agent name={} provider={} model={} max_iter={} tools={} rags={} s3={}",
                agent.name,
                agent.llm.provider,
                agent.llm.config.model,
                agent.max_iter,
                len(agent.tool_refs),
                len(agent.collection_refs),
                len(agent.s3_refs),
            )

            instructions, output_schema = self._parse_payload(request.payload)
            logger.opt(lazy=True).debug(
                "task instructions={} has_output_schema={}",
                lambda: redact_value(instructions),
                lambda: output_schema is not None,
            )

            if output_schema:
                logger.opt(lazy=True).debug(
                    "output_schema={}",
                    lambda: _describe_output_schema(output_schema),
                )

            resolved = await self._deps.resolver.resolve(
                agent,
                request,
                knowledge_sink=emitter,
                is_cancelled=is_cancelled,
                register_secret=emitter.register_secret,
            )
            logger.debug(
                "resolved tools={} attachments={}",
                [s.name for s in resolved.tools.tool_specs()],
                len(resolved.attachments),
            )

            messages = self._prompt_builder.build(
                agent,
                instructions=instructions,
                output_schema=output_schema,
                attachments=resolved.attachments,
            )
            _corr_id = request.correlation_id
            logger.opt(lazy=True).debug(
                "prompt messages correlation_id={} messages={}",
                lambda: _corr_id,
                lambda: redact_messages(messages),
            )

            for message in messages:
                resolved.context.append_message(message)

            result = await run_task_through_loop(
                self._deps,
                agent,
                resolved.context,
                resolved.tools,
                output_schema,
                emitter,
                max_iter_fn=_default_max_iter,
                schema_max_retries_fn=_schema_max_retries,
            )

            logger.info(
                "single_task done correlation_id={} stop_reason={} iterations={} tool_invocations={}",
                request.correlation_id,
                result.stop_reason,
                result.iterations,
                result.tool_invocations,
            )
            _corr_id_final = request.correlation_id
            logger.opt(lazy=True).debug(
                "final_text correlation_id={} text={}",
                lambda: _corr_id_final,
                lambda: redact_value(result.final_text),
            )
            await emitter.on_final(result)

        except AgentServiceError as error:
            logger.error(
                "single_task failed correlation_id={} error={}",
                request.correlation_id,
                format_exception_for_log(error),
            )
            await emitter.on_error(error)  # expected domain failure → agent.error; do NOT re-raise

        except Exception as error:
            logger.error(
                "single_task crashed correlation_id={} error={}",
                request.correlation_id,
                format_exception_for_log(error),
            )
            await emitter.on_error(error)  # unexpected failure → agent.error; do NOT re-raise

    def _parse_payload(self, payload: dict) -> tuple[str, dict | None]:
        instructions = payload.get("task_instructions") or payload.get("prompt")

        if not instructions:
            raise AgentServiceError("SINGLE_TASK payload missing 'task_instructions'")

        return instructions, payload.get("output_schema")
