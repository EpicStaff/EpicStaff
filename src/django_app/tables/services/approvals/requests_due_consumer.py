"""Acts on the Human approval requests manager finds due, read from the `approval.requests_due`
stream.

Manager only detects; this consumer acts. All django_app containers read the stream
through one consumer group, so an entry reaches exactly one of them. Every entry is
acknowledged even when acting on it failed: manager adds a new entry on its next sweep
while the request is still due, so a failure is retried without looping here.

Entries another consumer read but never acknowledged (a container recreated under a new
hostname) are taken over once idle for `STALE_ENTRY_IDLE_MILLISECONDS`, by a check that
runs at start and then at that interval.
"""

import time
from collections.abc import Callable

import redis
from src.shared.redis_streams import (
    APPROVAL_REQUESTS_DUE_CONSUMER_GROUP,
    APPROVAL_REQUESTS_DUE_REASON_FIELD,
    APPROVAL_REQUESTS_DUE_REQUEST_ID_FIELD,
    APPROVAL_REQUESTS_DUE_STREAM,
    ApprovalRequestDueReason,
)
from tables.services.approvals.decision_service import ApprovalDecisionService
from tables.services.approvals.resume_retry_service import ResumeRetryService
from tables.services.stream_request_consumer import StreamRequestConsumer
from utils.logger import logger

STALE_ENTRY_IDLE_MILLISECONDS = 30_000
TAKEOVER_BATCH_SIZE = 100


class ApprovalRequestsDueConsumer(StreamRequestConsumer):
    """Reads due approval requests through one consumer group and serves each entry."""

    stream = APPROVAL_REQUESTS_DUE_STREAM
    group = APPROVAL_REQUESTS_DUE_CONSUMER_GROUP
    description = "Approval requests-due consumer"

    def __init__(
        self,
        redis_client: redis.Redis,
        consumer_name: str,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        super().__init__(redis_client, consumer_name, sleep=sleep)
        self._clock = clock
        self._last_takeover_at: float | None = None
        self._resume_retry_service = ResumeRetryService()
        self._decision_service = ApprovalDecisionService()

    def start(self) -> None:
        """Join the group, serve this consumer's own unacknowledged entries, then take over
        those another consumer abandoned."""
        super().start()
        self._take_over_stale_entries()

    def process_new(self, block_milliseconds: int | None) -> int:
        """Serve one batch of new entries, then take over abandoned ones when that is due."""
        count = super().process_new(block_milliseconds)
        if (
            self._last_takeover_at is None
            or (self._clock() - self._last_takeover_at) * 1000 >= STALE_ENTRY_IDLE_MILLISECONDS
        ):
            self._take_over_stale_entries()
        return count

    def _take_over_stale_entries(self) -> None:
        self._last_takeover_at = self._clock()
        cursor = "0-0"
        while True:
            start_id = cursor
            cursor, claimed_entries, _trimmed_ids = self.redis_client.xautoclaim(
                self.stream,
                self.group,
                self.consumer_name,
                min_idle_time=STALE_ENTRY_IDLE_MILLISECONDS,
                start_id=start_id,
                count=TAKEOVER_BATCH_SIZE,
            )
            if claimed_entries:
                logger.warning(
                    "Took over {} unacknowledged due approval requests", len(claimed_entries)
                )
                self._handle(claimed_entries)
            # Redis returns "0-0" once the whole pending list is scanned; fakeredis returns
            # the start id instead.
            if cursor in ("0-0", start_id):
                return

    def _handle(self, entries: list) -> None:
        try:
            for entry_id, fields in entries:
                self._serve(entry_id, fields or {})
        finally:
            self._acknowledge([entry_id for entry_id, _fields in entries])

    def _serve(self, entry_id: str, fields: dict) -> None:
        reason = fields.get(APPROVAL_REQUESTS_DUE_REASON_FIELD)
        try:
            request_id = int(fields[APPROVAL_REQUESTS_DUE_REQUEST_ID_FIELD])
        except (KeyError, TypeError, ValueError):
            logger.error("Skipping due approval entry {}: no valid request id", entry_id)
            return
        if reason == ApprovalRequestDueReason.RESUME_RETRY:
            action = self._resume_retry_service.retry
        elif reason == ApprovalRequestDueReason.EXPIRED:
            action = self._decision_service.time_out
        else:
            logger.error("Skipping due approval entry {}: unknown reason {!r}", entry_id, reason)
            return
        try:
            action(request_id)
        except Exception:
            # Manager adds the entry again on its next sweep while the request is still due.
            logger.exception("Handling {} of approval request {} failed", reason, request_id)
