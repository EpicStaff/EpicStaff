"""Runs one job end to end and hands the outcome back to the manager.

Owns the lifecycle the pipeline steps must not: whatever the run does, the
per-execution directory is removed and the result (and any captured mutations) are
sent back. Storage credentials are not revoked here -- they are issued and revoked
by django_app, which owns them. The pipeline never raises -- a failed run lands in
the context -- so a result is always produced and sent.

It is also where injected secret values are scrubbed from the output
(src/shared/secret_scrubber.py). This is the last point that holds both the
plaintext values and the process's output, so scrubbing here covers every
downstream consumer -- PythonCodeResult, GraphSessionMessage, the SSE stream, the
tool observation handed to the LLM, and both container logs -- with no change in
Django or crew.

Masking of the job's user secrets is gated by the SANDBOX_MASK_SECRET environment
variable (default on), parsed into settings.MASK_SECRET and handed in as
mask_secrets. Only an explicit false value turns it off; a malformed one fails
startup. When it is false the user secrets are left out, so debugging can see real
values -- and those plaintext credentials then reach every consumer listed above,
including persisted rows and container logs. It is a development affordance, not
something to carry into an environment holding real credentials. The flag does not
cover values a pipeline step registers through ExecutionContext.mask_always() -- the
per-run storage credentials -- which the author never chose to see and which are
masked whatever the flag says.
"""

import asyncio
import shutil

from loguru import logger
from src.shared.bench_log import BENCH_LEVEL
from src.shared.secret_scrubber import scrub

from worker.application.context import ExecutionContext
from worker.application.pipeline import Pipeline
from worker.application.ports.result_sink import AbstractResultSink
from worker.domain.models import ExecutionResult, Job, NotRunReason

__all__ = ["ExecutionOrchestrator"]


class ExecutionOrchestrator:
    def __init__(
        self,
        pipeline: Pipeline,
        *,
        result_sink: AbstractResultSink,
        mask_secrets: bool,
    ):
        self._pipeline = pipeline
        self._result_sink = result_sink
        self._mask_secrets = mask_secrets

    async def execute(self, job: Job) -> None:
        context = ExecutionContext(job=job)
        try:
            await self._pipeline.run(context)
        finally:
            await self._finalize(context)

        result = self._build_result(context)
        logger.log(
            BENCH_LEVEL,
            "bench {checkpoint}",
            checkpoint="exec_end",
            session_id=job.session_id,
            execution_id=job.execution_id,
            returncode=result.returncode,
        )
        await self._result_sink.send(result, mutations=context.storage_mutations)

    async def fail(
        self,
        execution_id: str,
        message: str,
        *,
        session_id: int | None,
        reply_to_crew_channel: bool,
        not_run_reason: NotRunReason | None = None,
    ) -> None:
        """Send a failed result for a job without running it.

        Used when the job cannot or must not run -- it expired in the queue, or the
        worker failed around it -- so its producer still gets an outcome. The result is
        marked as not run, so it does not count as a completed execution.

        Args:
            message: Shown to the user as the run's stderr. A fixed text, never one
                built from an exception, which could quote the job's secrets.
            session_id: The job's session, when known; names it in the manager's BENCH
                checkpoint.
            reply_to_crew_channel: Echoed from the job, so the result goes to the
                channel its producer listens on.
            not_run_reason: Reported as the outcome of the manager's BENCH checkpoint;
                None reports the result as an ordinary failed run.
        """
        await self._result_sink.send(
            ExecutionResult(
                execution_id=execution_id,
                stderr=message,
                returncode=1,
                reply_to_crew_channel=reply_to_crew_channel,
                ran=False,
                session_id=session_id,
                not_run_reason=not_run_reason,
            )
        )

    def _build_result(self, context: ExecutionContext) -> ExecutionResult:
        # The scrub runs here, not in a pipeline step, so it covers every outcome --
        # including a step that failed after the child's output was captured, where
        # the pipeline stops before the capture step would have masked anything.
        stdout = context.stdout
        stderr = context.stderr
        result_data = context.result_data
        # User secrets are masked only when MASK_SECRET is on; values the steps
        # registered as always-masked (worker-issued credentials) are masked regardless.
        user_secret_values = (
            list((context.job.secrets or {}).values()) if self._mask_secrets else []
        )
        masked_values = [*user_secret_values, *context.always_masked]
        if masked_values:
            stdout = scrub(text=stdout, values=masked_values) or ""
            stderr = scrub(text=stderr, values=masked_values) or ""
            result_data = scrub(text=result_data, values=masked_values)
        return ExecutionResult(
            execution_id=context.job.execution_id,
            result=result_data,
            stdout=stdout,
            stderr=stderr,
            returncode=context.returncode if context.returncode is not None else 1,
            reply_to_crew_channel=context.job.reply_to_crew_channel,
            ran=True,
            session_id=context.job.session_id,
        )

    async def _finalize(self, context: ExecutionContext) -> None:
        if context.exec_dir is not None:
            try:
                await asyncio.to_thread(shutil.rmtree, context.exec_dir)
            except Exception as error:
                logger.warning("Failed to clean up {}: {}", context.exec_dir, error)
