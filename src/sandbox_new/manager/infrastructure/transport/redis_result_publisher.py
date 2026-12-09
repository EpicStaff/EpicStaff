"""Publishes finished executions to Redis for the producers to consume.

Results go to the result channel in the shape the existing consumers already read
(``result_data``/``stdout``/``stderr``/``returncode``/``error``); ``error`` is
``{code, detail}`` for a job the sandbox failed itself and None otherwise. The result
arrives with the failure's code only; the text the user reads for it is chosen here,
the one place a result leaves the sandbox. A result whose job asked for it goes to
crew's own result channel instead, so crew never has to sift through results meant for
django_app, agent or realtime. Both channel names are configured here from the
sandbox's own settings, never taken from a submission. Storage mutations, when
present, go to their own channel as the mutation event the storage consumer expects,
whichever result channel was used.
"""

import json
from typing import Literal

from common.contracts import ExecutionResultMessage
from common.failure_codes import SandboxFailureCode
from loguru import logger
from redis.asyncio import Redis
from src.shared.bench_log import BENCH_LEVEL

from manager.infrastructure.transport.result_publisher import AbstractResultPublisher

__all__ = ["RedisResultPublisher"]

# Shown for every failure the user can do nothing about and should not see the details
# of. The cause is in the log of the side that failed the job.
_SERVER_ERROR_DETAIL = "The code couldn't run because of a server error."

# The failures a user is told more about. Any other code -- including one this manager
# does not know, from a newer worker -- reads as a server error.
_FAILURE_DETAILS: dict[str, str] = {
    # Which isolation is missing, and how to change that, is the operator's business.
    SandboxFailureCode.ISOLATION_UNAVAILABLE: (
        "This server can't run code safely right now, so the code wasn't run."
    ),
    SandboxFailureCode.RESULT_TOO_LARGE: "The function's return value is too big to save.",
    SandboxFailureCode.TIMED_OUT: "The code ran longer than its time limit and was stopped.",
    SandboxFailureCode.RESULT_UNDELIVERABLE: "Sandbox could not deliver the execution result.",
    SandboxFailureCode.OVERLOADED: "The server was too busy to run the code in time.",
    # uv's own output stays on the venv row: it is raw text, not a fact for the user.
    SandboxFailureCode.VENV_FAILED: "Couldn't install the libraries.",
    SandboxFailureCode.HOLD_TIMEOUT: "The libraries are still being installed.",
    # A worker lost mid-job can leave nothing quotable that is safe to show.
    SandboxFailureCode.WORKER_LOST: "Sandbox worker was lost; the job may not have finished.",
}

# The `outcome` label of the `exec_published` BENCH checkpoint for a job that never ran
# (or never came back), as opposed to "ok" or "failed". A label of the benchmark
# tooling, not of the contract: it may be renamed without touching the published code.
type NotRunReason = Literal[
    "venv_failed", "dispatch_failed", "hold_timeout", "worker_lost", "overloaded"
]

_NOT_RUN_REASONS: dict[str, NotRunReason] = {
    SandboxFailureCode.VENV_FAILED: "venv_failed",
    SandboxFailureCode.DISPATCH_FAILED: "dispatch_failed",
    SandboxFailureCode.HOLD_TIMEOUT: "hold_timeout",
    SandboxFailureCode.WORKER_LOST: "worker_lost",
    SandboxFailureCode.OVERLOADED: "overloaded",
}


class RedisResultPublisher(AbstractResultPublisher):
    def __init__(
        self,
        redis: Redis,
        *,
        result_channel: str,
        crew_result_channel: str,
        mutation_channel: str,
    ):
        self._redis = redis
        self._result_channel = result_channel
        self._crew_result_channel = crew_result_channel
        self._mutation_channel = mutation_channel

    async def publish(self, result: ExecutionResultMessage) -> None:
        payload = {
            "execution_id": result.execution_id,
            "result_data": result.result,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "returncode": result.returncode,
            "error": _render_failure(result.failure_code),
        }
        channel = (
            self._crew_result_channel if result.reply_to_crew_channel else self._result_channel
        )
        await self._redis.publish(channel, json.dumps(payload))
        logger.log(
            BENCH_LEVEL,
            "bench {checkpoint}",
            checkpoint="exec_published",
            session_id=result.session_id,
            execution_id=result.execution_id,
            outcome=_bench_outcome(result),
        )

        if result.mutations is not None and result.mutations.mutations:
            event = {
                "execution_id": result.execution_id,
                "org_prefix": result.mutations.org_prefix,
                "session_id": result.mutations.session_id,
                "mutations": result.mutations.mutations,
            }
            await self._redis.publish(self._mutation_channel, json.dumps(event))


def _render_failure(failure_code: str | None) -> dict[str, str] | None:
    """Turn the code of a sandbox failure into the error the producers read."""
    if failure_code is None:
        return None
    # Only code and detail: the producers' contract is a dict of strings.
    return {
        "code": failure_code,
        "detail": _FAILURE_DETAILS.get(failure_code, _SERVER_ERROR_DETAIL),
    }


def _bench_outcome(result: ExecutionResultMessage) -> str:
    if not_run_reason := _NOT_RUN_REASONS.get(result.failure_code):
        return not_run_reason
    return "ok" if result.returncode == 0 else "failed"
