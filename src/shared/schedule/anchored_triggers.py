"""APScheduler triggers that repeat every N weeks or N months counted from the schedule's start.

A cron step (`week="*/N"`, `month="*/N"`) counts calendar week and month numbers and starts
over every January, so "every 5 months from November" would fire in November, January and
June. These triggers count whole periods from the week or month that holds the start instead.

Fire times are wall-clock times in the schedule's timezone, so a DST change does not move
them. A wall time skipped by a spring-forward runs at the first instant after the gap
(03:30 on a day the clocks jump from 03:00 to 04:00 runs at 04:00). A wall time repeated by
a fall-back runs once, at its first occurrence.

Like the daily cron trigger, runs fall on whole minutes: a start of 09:00:30 runs once at
09:00:30 and every later time at 09:00:00.
"""

import calendar
from abc import ABC, abstractmethod
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta, tzinfo

from apscheduler.triggers.base import BaseTrigger

# A fire time is looked up from one period before the one holding the search start, in case a
# DST gap pushed that period's last fire across the boundary, through two periods after it.
_PERIODS_SEARCHED = 4


class AnchoredCalendarTrigger(BaseTrigger, ABC):
    """Fire at the start's time of day on a grid of `every`-sized calendar periods.

    Period k (k >= 0) is the (k * every)-th week or month after the one holding `start`.
    Subclasses say where a period begins and which dates in it fire. No fire time is
    earlier than `start` or later than `end`.
    """

    def __init__(
        self,
        start: datetime,
        every: int,
        timezone: tzinfo,
        end: datetime | None = None,
    ):
        """Build a trigger anchored at `start`.

        Args:
            start: First moment the trigger may fire; tz-aware. Its local date picks period 0
                and its local time of day, in whole minutes, is when every later run fires.
            every: Length of one period in weeks or months; >= 1.
            timezone: The schedule's timezone: periods, dates and times of day are local to it.
            end: Last moment the trigger may fire; tz-aware. None repeats forever.
        """
        self.start = start
        self.every = every
        self.timezone = timezone
        self.end = end
        self._local_start = start.astimezone(timezone).replace(tzinfo=None)
        self._time_of_day = self._local_start.time().replace(second=0, microsecond=0)

    def get_next_fire_time(
        self, previous_fire_time: datetime | None, now: datetime
    ) -> datetime | None:
        if previous_fire_time is None:
            earliest = max(now, self.start)
        else:
            # Not bounded by `now`, like CronTrigger: APScheduler walks the fires missed while
            # it was not running to decide which of them still run.
            earliest = previous_fire_time + timedelta(microseconds=1)

        first_period = max(self._period_of(earliest.astimezone(self.timezone).date()) - 1, 0)
        for period in range(first_period, first_period + _PERIODS_SEARCHED):
            for fire_date in self._fire_dates(period):
                fire_time = self._fire_time_on(fire_date)
                if fire_time < earliest:
                    continue
                if self.end is not None and fire_time > self.end:
                    return None
                return fire_time
        return None

    @abstractmethod
    def _period_of(self, local_date: date) -> int:
        """Return the index of the period holding `local_date`; negative before the start's."""

    @abstractmethod
    def _fire_dates(self, period: int) -> Iterable[date]:
        """Return the local dates the trigger fires on in `period`, in ascending order."""

    def _fire_time_on(self, local_date: date) -> datetime:
        if local_date == self._local_start.date():
            # The start itself, even when its wall time is the repeated hour of a fall-back.
            return self.start.astimezone(self.timezone)
        return self._resolve_wall_time(datetime.combine(local_date, self._time_of_day))

    def _resolve_wall_time(self, local: datetime) -> datetime:
        first_reading = local.replace(tzinfo=self.timezone, fold=0)
        if first_reading.astimezone(UTC).astimezone(self.timezone).replace(tzinfo=None) == local:
            return first_reading
        # `local` falls in a spring-forward gap. Read with fold=1 it lands before the
        # transition, with fold=0 after it; bisect to the transition, the gap's first instant.
        before = int(local.replace(tzinfo=self.timezone, fold=1).timestamp())
        after = int(first_reading.timestamp())
        offset_after = datetime.fromtimestamp(after, self.timezone).utcoffset()
        while after - before > 1:
            middle = (before + after) // 2
            if datetime.fromtimestamp(middle, self.timezone).utcoffset() == offset_after:
                after = middle
            else:
                before = middle
        return datetime.fromtimestamp(after, self.timezone)

    def __repr__(self) -> str:
        return (
            f"<{type(self).__name__} (every={self.every}, start='{self.start}', "
            f"end='{self.end}', timezone='{self.timezone}')>"
        )


class EveryNWeeksTrigger(AnchoredCalendarTrigger):
    """Fire on the given weekdays of every `every`-th week, counted from the start's week.

    Weeks run Monday to Sunday. Weekdays of the start's week that fall before the start are
    skipped, like any other time before the start.
    """

    def __init__(
        self,
        start: datetime,
        every: int,
        timezone: tzinfo,
        weekdays: Iterable[int],
        end: datetime | None = None,
    ):
        """Build the trigger; `weekdays` are 0 (Monday) to 6 (Sunday) and must not be empty."""
        super().__init__(start, every, timezone, end)
        self.weekdays = sorted(set(weekdays))
        self._first_monday = self._local_start.date() - timedelta(days=self._local_start.weekday())

    def _period_of(self, local_date: date) -> int:
        return (local_date - self._first_monday).days // 7 // self.every

    def _fire_dates(self, period: int) -> Iterable[date]:
        monday = self._first_monday + timedelta(weeks=period * self.every)
        return [monday + timedelta(days=weekday) for weekday in self.weekdays]


class EveryNMonthsTrigger(AnchoredCalendarTrigger):
    """Fire on the start's day of every `every`-th month, counted from the start's month.

    In a month shorter than that day the trigger fires on the month's last day instead, and
    returns to the start's day in the months after: from January 31, monthly runs fall on
    February 28 (29 in a leap year), March 31, April 30.
    """

    def __init__(
        self,
        start: datetime,
        every: int,
        timezone: tzinfo,
        end: datetime | None = None,
    ):
        super().__init__(start, every, timezone, end)
        self._first_month = self._month_number(self._local_start.date())

    @staticmethod
    def _month_number(local_date: date) -> int:
        return local_date.year * 12 + local_date.month - 1

    def _period_of(self, local_date: date) -> int:
        return (self._month_number(local_date) - self._first_month) // self.every

    def _fire_dates(self, period: int) -> Iterable[date]:
        year, month_index = divmod(self._first_month + period * self.every, 12)
        month = month_index + 1
        last_day = calendar.monthrange(year, month)[1]
        return [date(year, month, min(self._local_start.day, last_day))]
