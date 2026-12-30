"""Admission control at the door: refuse work the sandbox cannot finish in time.

Five checks, all answered with `SandboxOverloadedError` (a 503 with `Retry-After`):

- A hard cap on executions in flight (reserved, queued or running), so a flood of
  submissions cannot grow memory without bound.
- A separate cap on held executions, those waiting for their venv to finish building.
  Held jobs never count toward the in-flight cap: one tenant whose venv rebuilds, or
  hangs while building, could otherwise fill every slot with jobs that cannot run and
  lock every other organization out. A held job that is released to the queue joins the
  in-flight count from then on.
- A cap on what one organization has accepted, keyed by the opaque scope the producer
  sends: its executions reserved, held, queued or running. It bounds how much of the
  global caps one organization can fill -- the held cap included, as a held job joins
  the queue without being judged again. A submission without a scope is judged on the
  global caps alone. It does not reserve run slots: the worker's slots are shared, so one
  organization's long runs can occupy all of them unless the cap is set below the
  worker's run floor.
- A queue-wait prediction for jobs that would be queued now: when no worker slot is
  free, the expected wait is the jobs ahead divided by the recent drain rate, and a job
  that would wait longer than the queue timeout is refused up front rather than failed
  later in the queue. The queue serves organizations in turn, so the jobs ahead are the
  running ones, the submitter's own organization's waiting ones and, from each other
  organization, at most one more than that: one organization's backlog does not make
  another's job look too slow to admit. With no drain rate yet (cold start) only the
  caps apply.
- A re-POST of an execution id whose first request is still being admitted: its outcome
  is not known yet, so the re-POST is told to come back rather than answered.

Every refusal is logged where it is made, as an `intake_refused` BENCH checkpoint with
its reason and Retry-After.
"""

import math
from collections import Counter
from collections.abc import Callable
from typing import ClassVar, Literal

from loguru import logger
from src.shared.bench_log import BENCH_LEVEL

from manager.application.ports import WorkerSlots
from manager.application.registry import ExecutionRegistry
from manager.domain.errors import BaseError

__all__ = [
    "DEFAULT_RETRY_AFTER_SECONDS",
    "HELD_LIMIT_RETRY_AFTER_SECONDS",
    "MAX_RETRY_AFTER_SECONDS",
    "MIN_RETRY_AFTER_SECONDS",
    "SUBMISSION_IN_PROGRESS_RETRY_AFTER_SECONDS",
    "IntakeGate",
    "SandboxOverloadedError",
]

# Retry-After when there is no wait prediction to derive it from (a cap rejection).
DEFAULT_RETRY_AFTER_SECONDS = 5
# Retry-After when the held cap is reached. Held jobs leave only as venv builds finish,
# which takes far longer than a queue slot frees up, so the caller backs off longer.
HELD_LIMIT_RETRY_AFTER_SECONDS = 30
# A predicted Retry-After is never shorter than this, so a client does not spin.
MIN_RETRY_AFTER_SECONDS = 1
# Nor longer than this: the prediction gets less reliable the further out it looks.
MAX_RETRY_AFTER_SECONDS = 30
# A re-POST that arrives while the first request for its id is still being admitted is
# told to come back this soon: by then the first request has its outcome.
SUBMISSION_IN_PROGRESS_RETRY_AFTER_SECONDS = 1

type RefusalReason = Literal["cap", "org_cap", "prediction", "held_cap", "in_progress"]


class SandboxOverloadedError(BaseError):
    """The sandbox cannot take another execution now.

    Declared with the gate that raises it, not in the domain: admission is a matter of
    the service's own load, not a rule about venvs, wheels or jobs.

    Args:
        retry_after: Seconds the caller should wait before re-posting.
    """

    code: ClassVar[str] = "overloaded"
    default_message: str = "The sandbox is full; retry later."

    def __init__(self, *, retry_after: int) -> None:
        super().__init__()
        self.retry_after = retry_after


class IntakeGate:
    def __init__(
        self,
        registry: ExecutionRegistry,
        worker_slots: WorkerSlots,
        *,
        max_accepted: int,
        max_held: int,
        max_accepted_per_scope: int,
        queue_timeout: float,
        on_refusal: Callable[[RefusalReason], None] | None = None,
    ) -> None:
        """Build the gate.

        Args:
            on_refusal: Called with the reason of every refusal, for the caller's metrics.
        """
        self._on_refusal = on_refusal
        self._registry = registry
        self._worker_slots = worker_slots
        self._max_accepted = max_accepted
        self._max_held = max_held
        self._max_accepted_per_scope = max_accepted_per_scope
        self._queue_timeout = queue_timeout

    def check_not_in_progress(self, execution_id: str) -> None:
        """Refuse a re-POST while the first request for its id is still being admitted.

        That request may still be refused, so answering the re-POST QUEUED could promise
        a job that is never queued.

        Raises:
            SandboxOverloadedError: The id is reserved by a request not yet admitted.
        """
        if self._registry.is_reserved(execution_id):
            logger.info("Execution {} is still being admitted; re-POST told to retry", execution_id)
            raise self._refuse("in_progress", SUBMISSION_IN_PROGRESS_RETRY_AFTER_SECONDS)

    def check_capacity(self) -> None:
        """Refuse a request before its body is read when the in-flight cap is reached.

        Only the in-flight cap: before the body is read it is not known whether the job
        will be held, so the held cap is left to `admit`.

        Raises:
            SandboxOverloadedError: `max_accepted` executions are already in flight.
        """
        if self._registry.active_count >= self._max_accepted:
            raise self._refuse("cap", DEFAULT_RETRY_AFTER_SECONDS)

    def admit(self, execution_id: str, *, scope: str | None, will_be_held: bool) -> None:
        """Decide whether a submission that already holds a reservation may proceed.

        Args:
            execution_id: The submission's own id; its reservation is not counted
                against the caps it is being judged on.
            scope: The organization the submission belongs to; None leaves it to the
                global caps.
            will_be_held: Its venv is still building, so it waits outside the queue and
                its queue wait cannot be predicted yet; the held cap applies instead of
                the in-flight cap.

        Raises:
            SandboxOverloadedError: The cap that applies to the job is reached (its
                organization's share included), or the job would wait in the queue
                longer than the queue timeout.
        """
        if will_be_held:
            if self._registry.held_count >= self._max_held:
                raise self._refuse("held_cap", HELD_LIMIT_RETRY_AFTER_SECONDS)
            self._check_scope_share(execution_id, scope)
            return
        if self._registry.active_count_excluding(execution_id) >= self._max_accepted:
            raise self._refuse("cap", DEFAULT_RETRY_AFTER_SECONDS)
        self._check_scope_share(execution_id, scope)
        if self._worker_has_free_slot(execution_id):
            return
        drain_rate = self._registry.drain_rate()
        if drain_rate is None:
            return
        predicted_wait = (self._jobs_ahead(scope) + 1) / drain_rate
        if predicted_wait <= self._queue_timeout:
            return
        retry_after = math.ceil(predicted_wait - self._queue_timeout)
        raise self._refuse(
            "prediction", min(max(retry_after, MIN_RETRY_AFTER_SECONDS), MAX_RETRY_AFTER_SECONDS)
        )

    def _check_scope_share(self, execution_id: str, scope: str | None) -> None:
        if scope is None:
            return
        accepted = self._registry.accepted_count_in_scope(scope, excluding=execution_id)
        if accepted >= self._max_accepted_per_scope:
            raise self._refuse("org_cap", DEFAULT_RETRY_AFTER_SECONDS)

    def _jobs_ahead(self, scope: str | None) -> int:
        # The queue serves one job per scope in turn (`ScopeFairJobQueue`). A new job of
        # `scope` waits behind its own scope's waiting jobs and, from every other scope,
        # at most one job more than that; the running jobs are counted whole, as before.
        waiting: Counter[str | None] = self._registry.waiting_counts_by_scope()
        own_waiting = waiting.pop(scope, 0)
        others_ahead = sum(min(count, own_waiting + 1) for count in waiting.values())
        return self._registry.assigned_count + own_waiting + others_ahead

    def _worker_has_free_slot(self, execution_id: str) -> bool:
        # Counted from the registry, which is current, rather than from a free count the
        # worker reports: that would be up to a heartbeat old and double-count a burst.
        # Reservations of other submissions admitted at the same moment count too.
        guaranteed_slots = self._worker_slots()
        if guaranteed_slots is None:
            return False
        return self._registry.active_count_excluding(execution_id) < guaranteed_slots

    def _refuse(self, reason: RefusalReason, retry_after: int) -> SandboxOverloadedError:
        logger.log(
            BENCH_LEVEL,
            "bench {checkpoint}",
            checkpoint="intake_refused",
            reason=reason,
            retry_after=retry_after,
        )
        if self._on_refusal is not None:
            self._on_refusal(reason)
        return SandboxOverloadedError(retry_after=retry_after)
