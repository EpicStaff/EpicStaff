"""When the venv update checker runs the library update check.

Once at startup, then at the configured time of day (UTC) on every n-th day counted from
1970-01-01, so a restart never shifts which days the check runs on.
"""

import asyncio
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from manager.presentation.venv_update_checker import VenvUpdateChecker, next_update_check

NOON = time(12, 0)


def utc(year, month, day, hour, minute=0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def day_number(moment: datetime) -> int:
    return (moment.date() - date(1970, 1, 1)).days


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (utc(2026, 12, 11, 10), utc(2026, 12, 11, 12)),
        (utc(2026, 12, 11, 13), utc(2026, 12, 12, 12)),
        # Exactly at the slot: that round is the one running now, so the next is tomorrow.
        (utc(2026, 12, 11, 12), utc(2026, 12, 12, 12)),
    ],
)
def test_daily_runs_at_the_next_time_of_day(now, expected):
    assert next_update_check(now, every_days=1, at=NOON) == expected


@pytest.mark.parametrize("hour_offset", range(0, 24 * 7, 5))
def test_every_three_days_runs_on_days_counted_from_a_fixed_date(hour_offset):
    now = utc(2026, 12, 1, 0) + timedelta(hours=hour_offset)

    next_run = next_update_check(now, every_days=3, at=time(15, 0))

    assert next_run > now
    assert next_run - now <= timedelta(days=3)
    assert next_run.time() == time(15, 0)
    assert day_number(next_run) % 3 == 0


def test_a_restart_anywhere_in_a_cycle_points_at_the_same_next_run():
    """2026-12-12 is day 20799, divisible by 3: the next run from any moment of the two days
    before it is its noon."""
    expected = utc(2026, 12, 12, 12)

    for now in (utc(2026, 12, 10, 12, 1), utc(2026, 12, 11, 1), utc(2026, 12, 12, 11, 59)):
        assert next_update_check(now, every_days=3, at=NOON) == expected


def test_a_moment_in_another_time_zone_is_read_as_utc():
    kyiv = datetime(2026, 12, 11, 13, 30, tzinfo=ZoneInfo("Europe/Kyiv"))

    # 13:30 in Kyiv is 11:30 UTC: noon UTC is still ahead today, though 13:30 local is past noon.
    assert next_update_check(kyiv, every_days=1, at=NOON) == utc(2026, 12, 11, 12)


class StubCheckOrchestrator:
    """Counts the rounds the runner asks for, and fails each one when told to."""

    def __init__(self, fail: Exception | None = None):
        self.rounds = 0
        self.fail = fail

    async def check_all(self) -> None:
        self.rounds += 1
        if self.fail is not None:
            raise self.fail


def stop_after(sleeps_allowed: int, recorded: list[float]):
    """A sleep that records each wait, then cancels the runner on the last one."""

    async def sleep(seconds: float) -> None:
        recorded.append(seconds)
        if len(recorded) == sleeps_allowed:
            raise asyncio.CancelledError

    return sleep


async def test_runs_once_at_start_then_sleeps_until_each_scheduled_moment():
    orchestrator = StubCheckOrchestrator()
    moments = iter([utc(2026, 12, 11, 10), utc(2026, 12, 11, 12, 0)])
    sleeps: list[float] = []
    checker = VenvUpdateChecker(
        orchestrator, every_days=1, at=NOON, clock=lambda: next(moments), sleep=stop_after(2, sleeps)
    )

    with pytest.raises(asyncio.CancelledError):
        await checker.run()

    assert orchestrator.rounds == 2
    assert sleeps == [2 * 60 * 60, 24 * 60 * 60]


async def test_a_failed_round_does_not_stop_the_next():
    orchestrator = StubCheckOrchestrator(fail=RuntimeError("the database went away"))
    checker = VenvUpdateChecker(
        orchestrator,
        every_days=1,
        at=NOON,
        clock=lambda: utc(2026, 12, 11, 10),
        sleep=stop_after(2, []),
    )

    with pytest.raises(asyncio.CancelledError):
        await checker.run()

    assert orchestrator.rounds == 2
