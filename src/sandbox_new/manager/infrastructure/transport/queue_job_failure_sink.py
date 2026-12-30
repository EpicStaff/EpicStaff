"""Routes a pre-run job failure down the same result path as a real execution.

Builds a failed `ExecutionResultMessage`, its failure coded with the reason the job
never ran, and puts it on the result queue, so it flows through the result consumer
and publisher exactly like a worker result -- the consumer never has to know the job
never reached the worker.
"""

import asyncio

from common.contracts import ExecutionResultMessage
from common.failure_codes import SandboxFailureCode
from common.result_recipients import ResultRecipient

from manager.application.ports import AbstractJobFailureSink

__all__ = ["QueueJobFailureSink"]


class QueueJobFailureSink(AbstractJobFailureSink):
    def __init__(self, queue: asyncio.Queue[ExecutionResultMessage]):
        self._queue = queue

    async def fail(
        self,
        execution_id: str,
        failure: SandboxFailureCode,
        *,
        session_id: int | None,
        reply_to: ResultRecipient,
    ) -> None:
        await self._queue.put(
            ExecutionResultMessage(
                execution_id=execution_id,
                returncode=1,
                failure_code=failure.value,
                reply_to=reply_to,
                session_id=session_id,
            )
        )
