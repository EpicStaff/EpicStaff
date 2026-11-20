"""One background sync of one market source, as the worker runs it for a stream entry."""

import secrets
from collections.abc import Callable

from django.utils import timezone
from utils.logger import logger

from plugins.configuration.market_sync_interval import market_sync_interval
from plugins.exceptions import MarketError
from plugins.market.automatic_market_updates import AutomaticMarketUpdates
from plugins.market.market_alerts import MarketStaleAlert
from plugins.market.market_key_proposal_alert import MarketKeyProposalAlert
from plugins.market.market_revocation_alert import MarketRevocationAlert
from plugins.market.market_revocation_notices import MarketRevocationNotices
from plugins.market.market_sync_schedule import MarketSyncSchedule
from plugins.market.market_sync_service import (
    SYNC_TRIGGER_REQUESTED,
    SYNC_TRIGGER_SCHEDULED,
    MarketSyncService,
)
from plugins.models import MarketFailureCode, MarketSource


class MarketSyncJob:
    """Claim a queued source, sync it, release it and schedule its next sync; then, each on its
    own, email about new keys the market proposes and send the stale alert if it is due and,
    after a sync the source accepted, warn about revoked plugins and update the plugins of an
    `automatic` source.

    Args:
        service: Syncs the source and records the outcome.
        key_proposal_alert: Emails the Superadmins about keys the source's market proposes.
        schedule: Queues the sync a change asked for while this one ran.
        stale_alert: Emails the Superadmins once the source's index has expired.
        revocation_notices: Copies the source's revocations onto the plugins bound to it.
        revocation_alert: Emails the Superadmins about the revocations found.
        automatic_updates: Updates the plugins bound to an `automatic` source.
    """

    def __init__(
        self,
        service: MarketSyncService | None = None,
        stale_alert: MarketStaleAlert | None = None,
        revocation_notices: MarketRevocationNotices | None = None,
        revocation_alert: MarketRevocationAlert | None = None,
        automatic_updates: AutomaticMarketUpdates | None = None,
        key_proposal_alert: MarketKeyProposalAlert | None = None,
        schedule: MarketSyncSchedule | None = None,
    ):
        self._service = service or MarketSyncService()
        self._key_proposal_alert = key_proposal_alert or MarketKeyProposalAlert()
        self._schedule = schedule or MarketSyncSchedule()
        self._stale_alert = stale_alert or MarketStaleAlert()
        self._revocation_notices = revocation_notices or MarketRevocationNotices()
        self._revocation_alert = revocation_alert or MarketRevocationAlert()
        self._automatic_updates = automatic_updates or AutomaticMarketUpdates()

    def run(self, source_id: int, requested_by: int | None) -> None:
        """Sync the source if it is queued and no sync of it is running.

        The claim is one conditional update (`sync_started_at` set, `sync_queued_at` cleared,
        only while queued and not started), so an entry that is a duplicate, was added again
        after it was lost, or arrives after the sync it asked for is skipped. Any error of the
        sync is recorded on the source as `market_sync_error`, with a reference to the
        traceback logged under it, and never reaches the caller, so the next entry is served
        as usual. Whatever happened, the claim is released and the next sync is scheduled an
        interval (PLUGINS_MARKET_SYNC_INTERVAL_MINUTES) after this one ended; a sync a change
        asked for meanwhile (`MarketSyncSchedule.request(rerun_if_running=True)`) is queued at
        once.

        The steps after the release run outside the claim, so a long one (automatic updates
        download packages) never makes the sync look stopped to the recovery. Each step's
        error is logged with a reference and stops neither the next step nor the caller.
        The new-key email and the stale alert run whatever the sync's outcome: a market's
        proposal can arrive with a sync that fails. Revocations run before automatic updates: a
        revoked running version is reported even when this same sync goes on to update the
        plugin, which ran it meanwhile.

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
        accepted = False
        try:
            accepted = self._sync(source_id, trigger)
        finally:
            # Conditional on this claim: a claim released as stopped and taken again since
            # belongs to another run.
            if MarketSource.objects.filter(pk=source_id, sync_started_at=claimed_at).update(
                sync_started_at=None, next_sync_at=timezone.now() + market_sync_interval()
            ):
                self._run_step("rerun", source_id, lambda: self._schedule.queue_rerun(source_id))
        self._run_step("key_proposals", source_id, lambda: self._key_proposal_alert.send(source_id))
        self._run_step("stale_alert", source_id, lambda: self._stale_alert.send_if_due(source_id))
        if not accepted:
            return
        self._run_step("revocations", source_id, lambda: self._warn_about_revocations(source_id))
        self._run_step(
            "automatic_updates", source_id, lambda: self._automatic_updates.run(source_id)
        )

    def _warn_about_revocations(self, source_id: int) -> None:
        self._revocation_alert.send(source_id, self._revocation_notices.reconcile(source_id))

    @staticmethod
    def _run_step(name: str, source_id: int, step: Callable[[], None]) -> None:
        try:
            step()
        except Exception:
            logger.exception(
                "Market source {}: the {} step after the sync stopped on an unexpected error "
                "(reference {})",
                source_id,
                name,
                secrets.token_hex(6),
            )

    def _sync(self, source_id: int, trigger: str) -> bool:
        """Whether the source's files were accepted; every failure is recorded on the source."""
        attempted_at = timezone.now()
        try:
            source = MarketSource.objects.filter(pk=source_id).first()
            if source is None:
                logger.info("Market source {} was removed before its sync started", source_id)
                return False
            return self._service.sync(source, actor=None, trigger=trigger)
        except MarketError as error:
            if error.failure_code != MarketFailureCode.SOURCE_NOT_FOUND:
                self._record_unexpected(source_id, attempted_at, trigger)
                return False
            logger.info("Market source {} was removed during its sync", source_id)
        except Exception:
            self._record_unexpected(source_id, attempted_at, trigger)
        return False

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
