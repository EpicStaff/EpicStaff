"""Every 60 s, check each ready plugin database from `postgres`, and restore or fail closed.

First, once per database server, for every placement with a database that is not being removed
(ready or not, and without taking its lock):

0. **Long transactions**: every app-role session whose transaction has been open longer than
   `transaction_seconds` (`ES_PLUGINS_DB_TRANSACTION_SECONDS`) is ended, and
   `plugins.database.transaction_ended` logged with the plugin, the pid and how long it was open.
   All plugin databases share one server, and one plugin's open transaction is part of the
   snapshot of every other plugin's sessions there, so VACUUM in their databases keeps the dead
   rows newer than it until it ends. The node does this itself because a plugin can switch off
   `idle_in_transaction_session_timeout` and `transaction_timeout` in its own session. The
   bound is the limit plus up to one interval. Ending an app session does not get in the way
   of provisioning, a migration or a backup, so it needs no lock. Seeing when another role's
   transaction started needs `pg_read_all_stats`; without it this step is skipped, logged once
   until the grant appears.

Then, for each placement whose database is `ready` and whose lock is free (it is not being
provisioned), holding that lock:

1. **Permissions** (`ProvisioningAssertions.permission_problems`): a role attribute, a
   membership or a database privilege changed outside EpicStaff. The plugin's process is stopped
   and the placement reported `failed` until it is restarted; provisioning then checks again.
2. **The app role's limits** drifted (a plugin can rewrite its own role's settings): they are put
   back (`apply_app_limits`), `limits_restored_at` is set and `plugins.database.limits_restored`
   logged with the setting names, never their values.
3. **The owner can log in, or has a session open** (an agent died during a migration run, a
   migration gave the owner a password of its own, or someone changed it): it is set back to
   NOLOGIN, its sessions are ended, and `plugins.database.owner_login_closed` is logged. A
   session that does not end fails the placement, like a permission change.
4. **Size**: `pg_database_size` becomes `size_bytes`.

plugins_db not answering is logged once, until it answers again, and changes nothing. An SQL
error on one database is logged and that database is checked again at the next pass.
"""

import asyncio
import itertools
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Protocol

import psycopg
from loguru import logger

from es_plugins.database.app_role_limits import apply_app_limits
from es_plugins.database.connections import (
    DatabaseConnector,
    DatabaseProvisioningError,
    DatabaseUnreachableError,
    describe_error,
    end_long_transactions,
    sees_transaction_starts,
)
from es_plugins.database.migration_runner import close_owner_login
from es_plugins.database.placement_database import PlacementDatabase
from es_plugins.database.provisioner import database_size, log_database_failure
from es_plugins.database.provisioning_assertions import ProvisioningAssertions

CHECK_INTERVAL_SECONDS = 60.0
PERMISSIONS_CHANGED = "database permissions changed outside EpicStaff: "


class WatchedPlacement(Protocol):
    """A placement as the watchdog sees it (its controller)."""

    @property
    def database(self) -> PlacementDatabase | None: ...

    async def fail_database(self, error: str) -> None:
        """Stop the plugin's process and report the placement and its database failed."""


class DatabaseLimitsWatchdog:
    def __init__(
        self,
        connector: DatabaseConnector,
        placements: Callable[[], Iterable[WatchedPlacement]],
        on_change: Callable[[], None],
        *,
        transaction_seconds: float,
        assertions: ProvisioningAssertions | None = None,
        interval: float = CHECK_INTERVAL_SECONDS,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self._connector = connector
        self._placements = placements
        self._on_change = on_change
        self._transaction_seconds = transaction_seconds
        self._assertions = assertions or ProvisioningAssertions()
        self._interval = interval
        self._clock = clock
        self._unreachable = False
        self._blind_to_transactions = False

    async def check_once(self) -> None:
        """One pass, one admin session per database server: its long transactions, then each
        ready database on it."""
        watched = [placement for placement in self._placements() if _present(placement)]
        watched.sort(key=lambda placement: _server_key(placement.database))
        reachable = True
        for _, group in itertools.groupby(watched, key=lambda item: _server_key(item.database)):
            placements = list(group)
            try:
                async with self._connector.admin_session(
                    placements[0].database.desired.server
                ) as admin:
                    await self._end_long_transactions(admin, placements)
                    for placement in placements:
                        await self._check_placement(admin, placement)
            except DatabaseUnreachableError as error:
                reachable = False
                if not self._unreachable:
                    logger.warning("The limits watchdog cannot reach plugins_db: {}", error)
        if reachable and self._unreachable:
            logger.info("The limits watchdog reaches plugins_db again")
        self._unreachable = not reachable

    async def run(self) -> None:
        while True:
            try:
                await self.check_once()
            except Exception:
                # The watchdog must go on: one pass's unexpected error ends only that pass.
                logger.exception("The limits watchdog's pass failed")
            await asyncio.sleep(self._interval)

    async def _end_long_transactions(
        self, admin: psycopg.AsyncConnection, placements: list[WatchedPlacement]
    ) -> None:
        plugins_by_app_role = {
            placement.database.desired.app_role: placement.database.plugin
            for placement in placements
        }
        try:
            if not await self._sees_transaction_starts(admin):
                return
            ended = await end_long_transactions(
                admin, list(plugins_by_app_role), older_than_seconds=self._transaction_seconds
            )
        except psycopg.Error as error:
            if admin.broken:
                raise
            logger.warning(
                "The limits watchdog could not end long plugin transactions: {}",
                describe_error(error),
            )
            return
        for app_role, pid, seconds in ended:
            # An audit line, not an activity entry: no SQL text, which may carry plugin data.
            logger.warning(
                "plugins.database.transaction_ended plugin={} pid={} seconds={}",
                plugins_by_app_role[app_role],
                pid,
                round(seconds),
            )

    async def _sees_transaction_starts(self, admin: psycopg.AsyncConnection) -> bool:
        sees = await sees_transaction_starts(admin)
        if not sees and not self._blind_to_transactions:
            logger.warning(
                "The limits watchdog cannot see how long plugin transactions are open, so it ends "
                "none: plugins_admin lacks pg_read_all_stats. Grant it as the postgres superuser "
                "(see Upgrading to this version in the plugins operator guide)"
            )
        self._blind_to_transactions = not sees
        return sees

    async def _check_placement(
        self, admin: psycopg.AsyncConnection, placement: WatchedPlacement
    ) -> None:
        database = placement.database
        # Looked at again: the placement may have started provisioning since the pass began.
        if not _checkable(placement):
            return
        try:
            async with database.lock:
                violation = await self._check(admin, database)
        except psycopg.Error as error:
            if admin.broken:
                raise
            logger.warning(
                "The limits watchdog could not check the database of plugin {}: {}",
                database.plugin,
                describe_error(error),
            )
            return
        if violation is not None:
            log_database_failure(database.plugin, "assertion", violation)
            await placement.fail_database(violation)

    async def _check(
        self, admin: psycopg.AsyncConnection, database: PlacementDatabase
    ) -> str | None:
        """Check, restore and measure one database; return why it must fail, if it must."""
        desired = database.desired
        problems = await self._assertions.permission_problems(admin, desired)
        if problems:
            return PERMISSIONS_CHANGED + "; ".join(problems)
        drift = await self._assertions.drift(admin, desired)
        if drift.app_limits:
            await apply_app_limits(admin, desired)
            database.limits_restored_at = self._clock()
            logger.warning(
                "plugins.database.limits_restored plugin={} settings={}",
                database.plugin,
                ",".join(drift.app_limits),
            )
            self._on_change()
        if drift.owner_can_login or drift.owner_sessions:
            try:
                await close_owner_login(admin, desired.owner_role)
            except DatabaseProvisioningError as error:
                return str(error)
            # Something left the owner able to log in: an audit line, not an activity entry.
            logger.warning(
                "plugins.database.owner_login_closed plugin={} sessions_ended={}",
                database.plugin,
                drift.owner_sessions,
            )
        database.size_bytes = await database_size(admin, desired.database_name)
        return None


def _present(placement: WatchedPlacement) -> bool:
    return placement.database is not None and not placement.database.retired


def _checkable(placement: WatchedPlacement) -> bool:
    database = placement.database
    return database is not None and database.ready and not database.lock.locked()


def _server_key(database: PlacementDatabase) -> tuple[str, int]:
    return database.desired.server.host, database.desired.server.port
