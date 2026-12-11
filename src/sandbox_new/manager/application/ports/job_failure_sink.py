"""The port the orchestrator uses to report a job that never reached the worker.

When a job's venv has failed to build, the job cannot run -- but the consumer still
expects an outcome. The orchestrator reports it through this port as a failed result,
without knowing how it is delivered; the adapter routes it down the same result path
as a real execution.
"""

import abc

from common.failure_codes import SandboxFailureCode

__all__ = ["AbstractJobFailureSink"]


class AbstractJobFailureSink(abc.ABC):
    @abc.abstractmethod
    async def fail(
        self,
        execution_id: str,
        failure: SandboxFailureCode,
        *,
        session_id: int | None,
        reply_to_crew_channel: bool,
    ) -> None:
        """Report that ``execution_id`` failed before it could run.

        What the user reads for the failure is chosen by the result publisher, where the
        result leaves the sandbox -- not by the caller.

        Args:
            failure: Why it never ran (or never came back); the ``code`` of the
                result's error.
            reply_to_crew_channel: Route the failed result to crew's own result channel,
                the same way a real execution's result is routed. A job that never ran
                still has to answer on the channel its submitter is listening to.
        """
