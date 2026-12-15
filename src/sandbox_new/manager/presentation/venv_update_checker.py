"""Checks the venvs for newer library versions on a schedule.

Once when it starts, then at a time of day (UTC) on every n-th day counted from
1970-01-01, so a restart does not shift which days the check runs on. A failing round
is logged and the next one still runs.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta

from loguru import logger

from manager.application.orchestrators import VenvUpdateCheckOrchestrator

__all__ = ["VenvUpdateChecker", "next_update_check"]

# Days are counted from here, so which days the check runs on does not depend on when the
# manager last started.
_FIRST_DAY = date(1970, 1, 1)


def next_update_check(now: datetime, every_days: int, at: time) -> datetime:
    """Return the first moment after `now` the check runs.

    That is `at`, in UTC, on a day whose number since 1970-01-01 divides by `every_days`.
    """
    now = now.astimezone(UTC)
    for offset in range(every_days + 1):
        day = now.date() + timedelta(days=offset)
        moment = datetime.combine(day, at, tzinfo=UTC)
        if (day - _FIRST_DAY).days % every_days == 0 and moment > now:
            return moment
    raise AssertionError("A run within every_days + 1 days always exists.")


class VenvUpdateChecker:
    def __init__(
        self,
        orchestrator: VenvUpdateCheckOrchestrator,
        *,
        every_days: int,
        at: time,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self._orchestrator = orchestrator
        self._every_days = every_days
        self._at = at
        self._clock = clock
        self._sleep = sleep

    async def run(self) -> None:
        while True:
            try:
                await self._orchestrator.check_all()
            except Exception:
                logger.exception("A venv library update check round failed")
            now = self._clock()
            next_run = next_update_check(now, self._every_days, self._at)
            logger.info("Next venv library update check at {}", next_run.isoformat())
            await self._sleep((next_run - now).total_seconds())
