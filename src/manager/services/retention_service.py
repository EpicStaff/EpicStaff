import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, time, timedelta, tzinfo
from functools import partial
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from helpers.chat_retention_client import ChatRetentionClient
from helpers.logger import logger
from repositories.retention_repository import (
    OrgRetentionRow,
    RetentionInterruptedError,
    RetentionRepository,
)
from src.shared.retention import DataType, RetentionPolicy, effective_retention_days

PURGE_TIME = time(3, 30)
CHECK_INTERVAL_MINUTES = 15


class RetentionService:
    """Deletes sessions and chat conversations older than their retention, nightly per organization.

    A check every quarter hour queues the organizations whose local time has just reached or
    passed `PURGE_TIME` in their own timezone; one worker purges the queue one item at a time, so
    purges never run in parallel and a slow one delays later ones without dropping them.
    The queue is in memory: an item lost to a restart waits for its next night.

    For each organization the effective days are its own choice, or the instance default,
    clamped to the instance cap; 0 keeps the data forever. Sessions without a flow belong to
    no organization and follow the instance default and timezone. Conversations are purged by
    the chat service, and only when the chat is enabled. Audit events expire in the auditor,
    not here.

    Every organization and data type gets one log line with its count, also when the purge
    failed part-way, so deleted data always leaves a trace. One failure never stops the rest.

    Args:
        timezone: The instance timezone: the scheduler's zone, and the zone of organizations
            that chose none or whose zone cannot be loaded.
    """

    def __init__(
        self,
        repository: RetentionRepository,
        chat_client: ChatRetentionClient | None,
        policy: RetentionPolicy,
        timezone: tzinfo,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.repository = repository
        self.chat_client = chat_client
        self.policy = policy
        self.timezone = timezone
        self.clock = clock
        self.scheduler = AsyncIOScheduler(timezone=timezone)
        self._trigger = CronTrigger(minute="0,15,30,45", timezone=timezone)
        # Organization ids; None stands for the sessions that belong to no organization.
        # Settings are re-read when an item is purged, so a change made while it waited applies.
        self._queue: asyncio.Queue[int | None] = asyncio.Queue()
        # Items waiting or being purged, by org id (None for org-less sessions).
        self._pending: set[int | None] = set()
        self._worker: asyncio.Task | None = None

    async def start(self) -> None:
        if self._worker is not None:
            return
        self.scheduler.add_job(
            func=self.check,
            trigger=self._trigger,
            id="data_retention",
            name="DataRetention",
            replace_existing=True,
            misfire_grace_time=600,
            coalesce=True,
        )
        self.scheduler.start()
        self._worker = asyncio.create_task(self._work(), name="data_retention_worker")
        logger.info("RetentionService scheduled (every {} minutes).", CHECK_INTERVAL_MINUTES)

    def stop(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        if self._worker is not None:
            self._worker.cancel()
            self._worker = None
        while not self._queue.empty():
            self._queue.get_nowait()
        self._pending.clear()

    async def check(self) -> list[int | None]:
        """Queue the organizations whose local time in the current slot is `PURGE_TIME`.

        The slot is the clock rounded down to the quarter hour, so a check running a few
        minutes late still selects the right organizations.

        Returns:
            The queued items in queue order: organization ids ascending, then None for the
            sessions without an organization. An item already waiting or being purged is
            skipped and not returned.
        """
        slot = self._slot(self.clock())
        try:
            organizations = await self.repository.list_org_retention()
        except Exception as error:
            # The org-less sessions below still expire; the organizations wait for tomorrow.
            logger.opt(exception=error).error(
                "Retention: could not read the organizations' retention: {}", error
            )
            organizations = []

        queued: list[int | None] = []
        for organization in sorted(organizations, key=lambda row: row.org_id):
            if self._is_due(organization, slot) and self._enqueue(organization.org_id):
                queued.append(organization.org_id)
        if self._is_due_in(self.timezone, slot) and self._enqueue(None):
            queued.append(None)
        return queued

    async def drain(self) -> dict[str, int]:
        """Purge every queued item, one at a time, until the queue is empty.

        Returns:
            Items deleted per data type, ``{"sessions": n, "conversations": m}``, including
            what a purge deleted before it failed.
        """
        totals = {DataType.SESSIONS.value: 0, DataType.CONVERSATIONS.value: 0}
        while not self._queue.empty():
            item = self._queue.get_nowait()
            for data_type, deleted in (await self._purge_item(item)).items():
                totals[data_type] += deleted
        return totals

    async def _work(self) -> None:
        while True:
            item = await self._queue.get()
            await self._purge_item(item)

    def _enqueue(self, org_id: int | None) -> bool:
        if org_id in self._pending:
            return False
        self._pending.add(org_id)
        self._queue.put_nowait(org_id)
        return True

    @staticmethod
    def _slot(moment: datetime) -> datetime:
        moment = moment.astimezone(UTC)
        return moment.replace(
            minute=moment.minute - moment.minute % CHECK_INTERVAL_MINUTES, second=0, microsecond=0
        )

    def _is_due(self, organization: OrgRetentionRow, slot: datetime) -> bool:
        return self._is_due_in(self._zone_of(organization, slot), slot)

    @staticmethod
    def _is_due_in(zone: tzinfo, slot: datetime) -> bool:
        """Tell whether `PURGE_TIME` falls in (previous slot, slot] on `zone`'s wall clock.

        Wall times are compared naively, so a daylight-saving jump over `PURGE_TIME` makes the
        organization due at the first slot after it. The second pass of a repeated hour
        (`fold == 1`) is never due, so a repeated `PURGE_TIME` purges once.
        """
        local = slot.astimezone(zone)
        if local.fold:
            return False
        previous = (slot - timedelta(minutes=CHECK_INTERVAL_MINUTES)).astimezone(zone)
        candidate = datetime.combine(local.date(), PURGE_TIME)
        return previous.replace(tzinfo=None) < candidate <= local.replace(tzinfo=None)

    def _zone_of(self, organization: OrgRetentionRow, slot: datetime) -> tzinfo:
        if organization.timezone is None:
            return self.timezone
        try:
            return ZoneInfo(organization.timezone)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            # Skipping the organization would keep its expired data indefinitely. Warned only
            # in the instance's own slot, so the line appears once a night, not every check.
            if self._is_due_in(self.timezone, slot):
                logger.warning(
                    "Retention: organization {} has an unknown timezone {!r}; "
                    "using the instance timezone {}",
                    organization.org_id,
                    organization.timezone,
                    self.timezone,
                )
            return self.timezone

    async def _purge_item(self, org_id: int | None) -> dict[str, int]:
        """Purge one organization, or the sessions without one; never raises."""
        totals = {DataType.SESSIONS.value: 0, DataType.CONVERSATIONS.value: 0}
        try:
            organization = None
            if org_id is not None:
                organization = await self.repository.get_org_retention(org_id)
                if organization is None:
                    logger.info("Retention: organization {} no longer exists; skipped", org_id)
                    return totals
            now = self.clock()
            totals[DataType.SESSIONS.value] += await self._purge(
                DataType.SESSIONS,
                org_id,
                None if organization is None else organization.sessions_days,
                now,
                partial(self.repository.delete_expired_sessions, org_id),
            )
            if organization is not None and self.chat_client is not None:
                totals[DataType.CONVERSATIONS.value] += await self._purge(
                    DataType.CONVERSATIONS,
                    org_id,
                    organization.conversations_days,
                    now,
                    partial(self.chat_client.purge, org_id),
                )
        except Exception as error:
            logger.opt(exception=error).error(
                "Retention: purge of org={} failed: {}", org_id, error
            )
        finally:
            self._pending.discard(org_id)
        return totals

    async def _purge(
        self,
        data_type: DataType,
        org_id: int | None,
        chosen_days: int | None,
        now: datetime,
        purge: Callable[[datetime], Awaitable[int]],
    ) -> int:
        days = effective_retention_days(chosen_days, self.policy.rules[data_type])
        if days == 0:
            logger.info("Retention {} org={} days=0: kept forever", data_type.value, org_id)
            return 0
        cutoff = now - timedelta(days=days)
        try:
            deleted = await purge(cutoff)
        except RetentionInterruptedError as error:
            # A lock timeout lands here too: the rows are retried on the next run.
            logger.opt(exception=error).error(
                "Retention {} org={} days={}: deleted {} before failing: {}",
                data_type.value,
                org_id,
                days,
                error.deleted,
                error.__cause__,
            )
            return error.deleted
        except Exception as error:
            # One organization's failure must not keep the others' data past its retention.
            # The chat commits in batches before it answers, so some rows may be gone already.
            logger.opt(exception=error).error(
                "Retention {} org={} days={}: deleted count unknown, failed: {}",
                data_type.value,
                org_id,
                days,
                error,
            )
            return 0
        logger.info(
            "Retention {} org={} days={}: deleted {} older than {}",
            data_type.value,
            org_id,
            days,
            deleted,
            cutoff.isoformat(),
        )
        return deleted
