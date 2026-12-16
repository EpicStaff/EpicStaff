"""Fail the executions whose worker is gone, down the ordinary result path.

An assignment is released when its worker run is gone: restarted under a new boot id,
silent past the heartbeat threshold, or repeatedly not reporting a job it was handed.
Every such release must end in a result (every path does).
"""

from common.failure_codes import SandboxFailureCode

from manager.application.ports import AbstractJobFailureSink
from manager.application.registry import LostJob

__all__ = ["fail_lost_jobs"]


async def fail_lost_jobs(lost_jobs: list[LostJob], failure_sink: AbstractJobFailureSink) -> None:
    """Send a worker-lost failure result for each lost job."""
    for job in lost_jobs:
        await failure_sink.fail(
            job.execution_id,
            SandboxFailureCode.WORKER_LOST,
            session_id=job.session_id,
            reply_to_crew_channel=job.reply_to_crew_channel,
        )
