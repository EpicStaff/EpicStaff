"""One background sync of one market source, as the worker runs it for a stream entry."""

import secrets

from django.utils import timezone
from utils.logger import logger

from plugins.configuration.market_sync_interval import market_sync_interval
from plugins.exceptions import MarketError
from plugins.market.market_alerts import MarketStaleAlert
from plugins.market.market_sync_service import (
    SYNC_TRIGGER_REQUESTED,
    SYNC_TRIGGER_SCHEDULED,
    MarketSyncService,
)
from plugins.models import MarketFailureCode, MarketSource


class MarketSyncJob:
    """Claim a queued source, sync it, release it, schedule its next sync and send the stale
    alert if it is due.

    Args:
        service: Syncs the source and records the outcome.
        stale_alert: Emails the Superadmins once the source's index has expired.
    """

    def __init__(
        self, service: MarketSyncService | None = None, stale_alert: MarketStaleAlert | None = None
    ):
        self._service = service or MarketSyncService()
        self._stale_alert = stale_alert or MarketStaleAlert()

    def run(self, source_id: int, requested_by: int | None) -> None:
        """Sync the source if it is queued and no sync of it is running.

        The claim is one conditional update (`sync_started_at` set, `sync_queued_at` cleared,
        only while queued and not started), so an entry that is a duplicate, was added again
        after it was lost, or arrives after the sync it asked for is skipped. Any error of the
        sync is recorded on the source as `market_sync_error`, with a reference to the
        traceback logged under it, and never reaches the caller, so the next entry is served
        as usual. Whatever happened, the claim is released and the next sync is scheduled an
        interval (PLUGINS_MARKET_SYNC_INTERVAL_MINUTES) after this one ended.

        Args:
            requested_by: The id of the SuperAdmin who asked; None for the schedule. Only the
                log's `trigger` depends on it: the job logs the system as its actor.
        """
        claimed_at = timezone.now()
        claimed = MarketSource.objects.filter(
            pk=source_id, sync_queued_at__isnull=False, sync_started_at__isnull=True
        ).update(sync_started_at=claimed_at, sync_queued_at=None)
        if not claimed:
            logger.info("Market source {}: not queued or already syncing; entry skipped", source_id)
            return
        trigger = SYNC_TRIGGER_REQUESTED if requested_by is not None else SYNC_TRIGGER_SCHEDULED
        try:
            self._sync(source_id, trigger)
        finally:
            # Conditional on this claim: a claim released as stopped and taken again since
            # belongs to another run.
            MarketSource.objects.filter(pk=source_id, sync_started_at=claimed_at).update(
                sync_started_at=None, next_sync_at=timezone.now() + market_sync_interval()
            )
        self._stale_alert.send_if_due(source_id)

    def _sync(self, source_id: int, trigger: str) -> None:
        attempted_at = timezone.now()
        try:
            source = MarketSource.objects.filter(pk=source_id).first()
            if source is None:
                logger.info("Market source {} was removed before its sync started", source_id)
                return
            self._service.sync(source, actor=None, trigger=trigger)
        except MarketError as error:
            if error.failure_code != MarketFailureCode.SOURCE_NOT_FOUND:
                self._record_unexpected(source_id, attempted_at, trigger)
                return
            logger.info("Market source {} was removed during its sync", source_id)
        except Exception:
            self._record_unexpected(source_id, attempted_at, trigger)

    def _record_unexpected(self, source_id: int, attempted_at, trigger: str) -> None:
        reference = secrets.token_hex(6)
        logger.exception(
            "Market source {}: the sync stopped on an unexpected error (reference {})",
            source_id,
            reference,
        )
        failure = MarketError(
            MarketFailureCode.SYNC_ERROR,
            f"An unexpected error stopped this sync (reference {reference}); the last good "
            "listing is kept.",
        )
        try:
            self._service.record_failure(source_id, failure, attempted_at, None, trigger)
        except MarketError:
            logger.info("Market source {} was removed during its sync", source_id)
