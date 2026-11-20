"""When market sources sync: queued at a SuperAdmin's request or when the schedule says they are
due, at most one sync per source at a time.

A source is queued by one conditional update that sets `sync_queued_at` only while it is neither
queued nor syncing; the stream entry is added only when that update changed the row, once it is
committed. The worker then claims it (`MarketSyncJob`). So however many SuperAdmins click Sync
now, ticks arrive or containers run, a source has at most one sync queued and one running.

A change the running sync cannot see (a confirmed key, a new read token) does not queue a
second sync next to it: it marks the source (`sync_rerun_requested_at`), and the sync is queued
as the running one is released (`queue_rerun`).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial

import redis
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from utils.logger import logger

from plugins.audit import log_market_sync, log_market_sync_requested
from plugins.configuration.market_sync_interval import market_sync_interval
from plugins.exceptions import source_not_found
from plugins.market.market_sync_queue import enqueue_market_sync
from plugins.market.market_sync_service import SYNC_TRIGGER_SCHEDULED
from plugins.models import MarketFailureCode, MarketSource, MarketSyncStatus

# A sync takes a few minutes at worst (45 s of fetching, 60 s for the check's child, its own
# check, 120 s of images); one claimed or queued this long ago was lost with the worker that had
# it, or with its stream entry.
LOST_SYNC_AFTER = timedelta(minutes=15)
STOPPED_SYNC_MESSAGE = "The last sync stopped before it finished; the last good listing is kept."


@dataclass(frozen=True)
class ScheduleTick:
    """What one tick did: sources queued because they were due, queued sources whose lost
    entry was added again, and syncs found stopped and released."""

    queued: int
    requeued: int
    released: int


class MarketSyncSchedule:
    """Queue syncs of market sources: one on request, the due ones on each tick.

    Args:
        enqueue: Adds a source's entry to the sync stream.
    """

    def __init__(self, enqueue=enqueue_market_sync):
        self._enqueue = enqueue

    def request(self, source_id: int, actor, rerun_if_running: bool = False) -> bool:
        """Queue a sync of the source for `actor` (a SuperAdmin), unless one is queued or
        running already; return whether this call queued it.

        The entry is added once the caller's transaction commits.

        Args:
            rerun_if_running: The caller changed what a sync reads (a key, the read token): a
                sync running now started without the change, so mark the source for another
                sync once it is released. A queued sync has not started and reads the change.

        Raises:
            MarketError: `market_source_not_found`.
        """
        queued = self._queue(source_id, requested_by=actor.pk)
        if not queued and rerun_if_running:
            # Conditional on the sync still running; if it was released meanwhile, the source is
            # idle or queued again, and queuing now does what the mark would have.
            marked = MarketSource.objects.filter(
                pk=source_id, sync_started_at__isnull=False, sync_queued_at__isnull=True
            ).update(sync_rerun_requested_at=timezone.now(), sync_rerun_requested_by=actor)
            if not marked:
                queued = self._queue(source_id, requested_by=actor.pk)
        if not queued and not MarketSource.objects.filter(pk=source_id).exists():
            raise source_not_found()
        log_market_sync_requested(actor, source_id=source_id, queued=queued)
        return queued

    def queue_rerun(self, source_id: int) -> bool:
        """Queue the sync a change asked for while the last one ran, if one was asked for and
        the source is idle; clear the mark. Run right after a sync is released.

        Returns:
            Whether a sync was queued.
        """
        with transaction.atomic():
            source = (
                MarketSource.objects.select_for_update()
                .only("id", "sync_queued_at", "sync_started_at", "sync_rerun_requested_by")
                .filter(pk=source_id, sync_rerun_requested_at__isnull=False)
                .first()
            )
            if source is None or source.sync_started_at is not None:
                return False
            requested_by = source.sync_rerun_requested_by_id
            MarketSource.objects.filter(pk=source_id).update(
                sync_rerun_requested_at=None, sync_rerun_requested_by=None
            )
            if source.sync_queued_at is not None:
                return False
            return self._queue(source_id, requested_by=requested_by)

    def queue_due(self) -> ScheduleTick:
        """Handle a tick: release syncs that stopped, add again the entries that were lost, then
        queue every source whose `next_sync_at` has passed or is null, each in its own update.

        A sync claimed more than `LOST_SYNC_AFTER` ago is recorded as failing
        (`market_sync_error`, `STOPPED_SYNC_MESSAGE`) and scheduled an interval later, as any
        attempt is. A source queued that long ago and never claimed gets its entry again.
        """
        now = timezone.now()
        released = self._release_stopped(now)
        requeued = self._requeue_lost(now)
        due = (
            MarketSource.objects.filter(Q(next_sync_at__isnull=True) | Q(next_sync_at__lte=now))
            .filter(sync_queued_at__isnull=True, sync_started_at__isnull=True)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        queued = sum(self._queue(source_id, requested_by=None) for source_id in list(due))
        return ScheduleTick(queued=queued, requeued=requeued, released=released)

    def _queue(self, source_id: int, requested_by: int | None) -> bool:
        with transaction.atomic():
            queued = MarketSource.objects.filter(
                pk=source_id, sync_queued_at__isnull=True, sync_started_at__isnull=True
            ).update(sync_queued_at=timezone.now())
            if queued:
                transaction.on_commit(partial(self._add_entry, source_id, requested_by))
        return bool(queued)

    def _add_entry(self, source_id: int, requested_by: int | None) -> None:
        # The source is committed as queued, so a lost entry is not lost for good: the tick adds
        # it again once it has waited LOST_SYNC_AFTER. Failing the request or the tick here
        # would gain nothing.
        try:
            self._enqueue(source_id, requested_by)
        except redis.RedisError:
            logger.exception(
                "Market source {}: its sync is queued, but its stream entry could not be added; "
                "a tick adds it again",
                source_id,
            )

    def _release_stopped(self, now: datetime) -> int:
        stopped = MarketSource.objects.filter(sync_started_at__lt=now - LOST_SYNC_AFTER)
        released = 0
        for source_id, started_at in stopped.values_list("pk", "sync_started_at"):
            # Conditional on the claim seen, so a sync claimed again meanwhile is left alone.
            if MarketSource.objects.filter(pk=source_id, sync_started_at=started_at).update(
                sync_started_at=None,
                sync_status=MarketSyncStatus.FAILING,
                last_sync_attempt_at=started_at,
                sync_error_code=MarketFailureCode.SYNC_ERROR,
                sync_error_message=STOPPED_SYNC_MESSAGE,
                next_sync_at=now + market_sync_interval(),
            ):
                released += 1
                self.queue_rerun(source_id)
                log_market_sync(
                    None,
                    source_id=source_id,
                    trigger=SYNC_TRIGGER_SCHEDULED,
                    failure_code=MarketFailureCode.SYNC_ERROR,
                    failure_message=STOPPED_SYNC_MESSAGE,
                )
        return released

    def _requeue_lost(self, now: datetime) -> int:
        lost = MarketSource.objects.filter(
            sync_queued_at__lt=now - LOST_SYNC_AFTER, sync_started_at__isnull=True
        )
        requeued = 0
        for source_id, queued_at in lost.values_list("pk", "sync_queued_at"):
            with transaction.atomic():
                # The new time keeps the entry from being added again before LOST_SYNC_AFTER.
                if MarketSource.objects.filter(
                    pk=source_id, sync_queued_at=queued_at, sync_started_at__isnull=True
                ).update(sync_queued_at=now):
                    requeued += 1
                    transaction.on_commit(partial(self._add_entry, source_id, None))
        if requeued:
            logger.warning(
                "Market sync: {} queued sources had lost their entry; added again", requeued
            )
        return requeued
