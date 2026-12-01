from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from typing import ClassVar

from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from ..models import ScheduleTriggerNodePayload
from .anchored_triggers import EveryNMonthsTrigger, EveryNWeeksTrigger


def _ensure_aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


@dataclass(frozen=True)
class ScheduleTriggerContext:
    node: ScheduleTriggerNodePayload
    node_tz: tzinfo
    start_dt: datetime | None
    end_dt: datetime | None
    every: int
    weekdays: list[str]


@dataclass(frozen=True)
class StartClock:
    minute: int
    hour: int


class ScheduleTriggerStrategy(ABC):
    @staticmethod
    def _extract_start_clock(ctx: ScheduleTriggerContext) -> StartClock:
        """Cron-style fields of start_date_time in ctx.node_tz; falls back to midnight."""
        dt = _ensure_aware(ctx.node.start_date_time)
        if dt is None:
            return StartClock(minute=0, hour=0)
        local = dt.astimezone(ctx.node_tz)
        return StartClock(minute=local.minute, hour=local.hour)

    @staticmethod
    def _build_cron_trigger(ctx: ScheduleTriggerContext, crontab: str) -> CronTrigger:
        """5-field crontab + ctx start_date / end_date / tz. second='0' matches once-per-minute semantics."""
        minute, hour, day, month, day_of_week = crontab.split()
        return CronTrigger(
            second="0",
            minute=minute,
            hour=hour,
            day=day,
            month=month,
            day_of_week=day_of_week,
            timezone=ctx.node_tz,
            start_date=ctx.start_dt,
            end_date=ctx.end_dt,
        )

    @abstractmethod
    def build(self, ctx: ScheduleTriggerContext) -> BaseTrigger | None: ...


class RepeatTriggerStrategy(ScheduleTriggerStrategy):
    """A strategy for run_mode="repeat", building a trigger that fires every `every` units.

    `max_every` is the largest `every` the strategy builds a trigger for: one year in the
    strategy's unit, so a schedule runs at least once a year. Larger values are rejected
    when the node is saved and skipped when it is scheduled.
    """

    max_every: ClassVar[int]


class OnceTriggerStrategy(ScheduleTriggerStrategy):
    def build(self, ctx: ScheduleTriggerContext) -> BaseTrigger | None:
        if ctx.start_dt is None:
            return None
        return DateTrigger(run_date=ctx.start_dt, timezone=ctx.node_tz)


class SecondsTriggerStrategy(RepeatTriggerStrategy):
    # One year.
    max_every = 31_536_000

    def build(self, ctx: ScheduleTriggerContext) -> BaseTrigger:
        return IntervalTrigger(
            seconds=ctx.every,
            timezone=ctx.node_tz,
            start_date=ctx.start_dt,
            end_date=ctx.end_dt,
        )


class MinutesTriggerStrategy(RepeatTriggerStrategy):
    # One year.
    max_every = 525_600

    def build(self, ctx: ScheduleTriggerContext) -> BaseTrigger:
        return IntervalTrigger(
            minutes=ctx.every,
            timezone=ctx.node_tz,
            start_date=ctx.start_dt,
            end_date=ctx.end_dt,
        )


class HoursTriggerStrategy(RepeatTriggerStrategy):
    # One year.
    max_every = 8_760

    def build(self, ctx: ScheduleTriggerContext) -> BaseTrigger:
        return IntervalTrigger(
            hours=ctx.every,
            timezone=ctx.node_tz,
            start_date=ctx.start_dt,
            end_date=ctx.end_dt,
        )


class DaysTriggerStrategy(RepeatTriggerStrategy):
    # One year.
    max_every = 365

    def build(self, ctx: ScheduleTriggerContext) -> BaseTrigger:
        clock = self._extract_start_clock(ctx)
        if ctx.weekdays:
            return self._build_cron_trigger(
                ctx, f"{clock.minute} {clock.hour} * * {','.join(ctx.weekdays)}"
            )
        if ctx.every == 1:
            return self._build_cron_trigger(ctx, f"{clock.minute} {clock.hour} * * *")
        return IntervalTrigger(
            days=ctx.every,
            timezone=ctx.node_tz,
            start_date=ctx.start_dt,
            end_date=ctx.end_dt,
        )


class WeeksTriggerStrategy(RepeatTriggerStrategy):
    # One year.
    max_every = 52
    _WEEKDAY_SHORT = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

    def build(self, ctx: ScheduleTriggerContext) -> BaseTrigger | None:
        if ctx.start_dt is None:
            return None
        weekdays = [self._WEEKDAY_SHORT.index(weekday) for weekday in ctx.weekdays] or [
            ctx.start_dt.astimezone(ctx.node_tz).weekday()
        ]
        return EveryNWeeksTrigger(
            start=ctx.start_dt,
            every=ctx.every,
            timezone=ctx.node_tz,
            weekdays=weekdays,
            end=ctx.end_dt,
        )


class MonthsTriggerStrategy(RepeatTriggerStrategy):
    # One year.
    max_every = 12

    def build(self, ctx: ScheduleTriggerContext) -> BaseTrigger | None:
        if ctx.start_dt is None:
            return None
        return EveryNMonthsTrigger(
            start=ctx.start_dt,
            every=ctx.every,
            timezone=ctx.node_tz,
            end=ctx.end_dt,
        )


ONCE_STRATEGY: ScheduleTriggerStrategy = OnceTriggerStrategy()

UNIT_STRATEGIES: dict[str, RepeatTriggerStrategy] = {
    "seconds": SecondsTriggerStrategy(),
    "minutes": MinutesTriggerStrategy(),
    "hours": HoursTriggerStrategy(),
    "days": DaysTriggerStrategy(),
    "weeks": WeeksTriggerStrategy(),
    "months": MonthsTriggerStrategy(),
}
