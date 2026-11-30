from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from src.shared.models import ScheduleTriggerNodePayload
from src.shared.schedule.trigger_builder import build_trigger, max_every_for_unit

START = datetime(2030, 1, 1, 9, 0, tzinfo=UTC)
KYIV = ZoneInfo("Europe/Kyiv")

# The largest `every` per unit: one year, so a schedule runs at least once a year.
LIMITS = [
    pytest.param("seconds", 31_536_000, id="seconds"),
    pytest.param("minutes", 525_600, id="minutes"),
    pytest.param("hours", 8_760, id="hours"),
    pytest.param("days", 365, id="days"),
    pytest.param("weeks", 52, id="weeks"),
    pytest.param("months", 12, id="months"),
]


def _repeat_node(every: int, unit: str, **overrides) -> ScheduleTriggerNodePayload:
    return ScheduleTriggerNodePayload(
        id=1,
        node_name="schedule",
        graph=1,
        is_active=True,
        run_mode="repeat",
        start_date_time=START,
        every=every,
        unit=unit,
        end_type="never",
    ).model_copy(update=overrides)


def _kyiv(*fields: int) -> datetime:
    return datetime(*fields, tzinfo=KYIV)


def _kyiv_node(every: int, unit: str, start: datetime, **overrides) -> ScheduleTriggerNodePayload:
    return _repeat_node(every, unit, timezone="Europe/Kyiv", start_date_time=start, **overrides)


def _fire_times(node: ScheduleTriggerNodePayload, count: int) -> list[datetime]:
    """Walk the trigger from the node's start the way APScheduler does after each fire.

    Returned in UTC: Python never finds a wall time in a fall-back's repeated hour equal to
    a datetime in another zone, so the fire times are compared as instants.
    """
    trigger = build_trigger(node, ZoneInfo(node.timezone))
    fire_times: list[datetime] = []
    previous = None
    while len(fire_times) < count:
        previous = trigger.get_next_fire_time(previous, previous or node.start_date_time)
        if previous is None:
            break
        fire_times.append(previous.astimezone(UTC))
    return fire_times


@pytest.mark.parametrize(("unit", "limit"), LIMITS)
def test_max_every_for_unit(unit, limit):
    assert max_every_for_unit(unit) == limit


def test_max_every_for_unknown_unit_is_none():
    assert max_every_for_unit("years") is None


@pytest.mark.parametrize(("unit", "limit"), LIMITS)
def test_trigger_at_the_limit_builds_and_fires_after_start(unit, limit):
    trigger = build_trigger(_repeat_node(limit, unit), UTC)

    next_fire = trigger.get_next_fire_time(None, START)

    assert next_fire is not None
    assert next_fire >= START


@pytest.mark.parametrize(("unit", "limit"), LIMITS)
def test_trigger_above_the_limit_is_none(unit, limit):
    assert build_trigger(_repeat_node(limit + 1, unit), UTC) is None


@pytest.mark.parametrize("unit", ["seconds", "days", "weeks", "months"])
def test_trigger_with_negative_every_is_none(unit):
    assert build_trigger(_repeat_node(-1, unit), UTC) is None


@pytest.mark.parametrize("unit", ["weeks", "months"])
def test_repeat_without_start_is_none(unit):
    assert build_trigger(_repeat_node(1, unit, start_date_time=None), UTC) is None


@pytest.mark.parametrize(
    ("node", "expected"),
    [
        pytest.param(
            _kyiv_node(5, "months", _kyiv(2026, 11, 15, 9, 0)),
            [_kyiv(2026, 11, 15, 9, 0), _kyiv(2027, 4, 15, 9, 0), _kyiv(2027, 9, 15, 9, 0)],
            id="every-5-months-does-not-restart-in-january",
        ),
        pytest.param(
            _kyiv_node(12, "months", _kyiv(2026, 2, 28, 10, 15)),
            [_kyiv(2026, 2, 28, 10, 15), _kyiv(2027, 2, 28, 10, 15), _kyiv(2028, 2, 28, 10, 15)],
            id="every-12-months-is-yearly",
        ),
        pytest.param(
            _kyiv_node(1, "months", _kyiv(2027, 1, 31, 9, 0)),
            [
                _kyiv(2027, 1, 31, 9, 0),
                _kyiv(2027, 2, 28, 9, 0),
                _kyiv(2027, 3, 31, 9, 0),
                _kyiv(2027, 4, 30, 9, 0),
            ],
            id="day-31-falls-back-to-the-last-day-and-returns",
        ),
        pytest.param(
            _kyiv_node(1, "months", _kyiv(2028, 1, 31, 9, 0)),
            [_kyiv(2028, 1, 31, 9, 0), _kyiv(2028, 2, 29, 9, 0), _kyiv(2028, 3, 31, 9, 0)],
            id="day-31-in-a-leap-year",
        ),
        pytest.param(
            _kyiv_node(1, "months", _kyiv(2027, 1, 30, 9, 0)),
            [_kyiv(2027, 1, 30, 9, 0), _kyiv(2027, 2, 28, 9, 0), _kyiv(2027, 3, 30, 9, 0)],
            id="day-30",
        ),
        pytest.param(
            _kyiv_node(1, "months", _kyiv(2027, 1, 29, 9, 0)),
            [_kyiv(2027, 1, 29, 9, 0), _kyiv(2027, 2, 28, 9, 0), _kyiv(2027, 3, 29, 9, 0)],
            id="day-29-outside-a-leap-year",
        ),
        pytest.param(
            _kyiv_node(2, "weeks", _kyiv(2026, 12, 28, 9, 0), weekdays=["mon"]),
            [_kyiv(2026, 12, 28, 9, 0), _kyiv(2027, 1, 11, 9, 0), _kyiv(2027, 1, 25, 9, 0)],
            id="every-2-weeks-across-a-53-week-year",
        ),
        pytest.param(
            # Wednesday start: the Monday of that week is before the start, so it is skipped.
            _kyiv_node(2, "weeks", _kyiv(2026, 11, 25, 9, 0), weekdays=["thu", "mon"]),
            [
                _kyiv(2026, 11, 26, 9, 0),
                _kyiv(2026, 12, 7, 9, 0),
                _kyiv(2026, 12, 10, 9, 0),
                _kyiv(2026, 12, 21, 9, 0),
                _kyiv(2026, 12, 24, 9, 0),
            ],
            id="every-2-weeks-on-several-weekdays",
        ),
        pytest.param(
            _kyiv_node(3, "weeks", _kyiv(2026, 11, 25, 18, 45)),
            [_kyiv(2026, 11, 25, 18, 45), _kyiv(2026, 12, 16, 18, 45), _kyiv(2027, 1, 6, 18, 45)],
            id="no-weekdays-repeats-on-the-start-weekday",
        ),
        pytest.param(
            # Kyiv skips 03:00-04:00 on 2027-03-28.
            _kyiv_node(1, "weeks", _kyiv(2027, 3, 21, 3, 30)),
            [_kyiv(2027, 3, 21, 3, 30), _kyiv(2027, 3, 28, 4, 0), _kyiv(2027, 4, 4, 3, 30)],
            id="dst-spring-forward-runs-at-the-end-of-the-gap",
        ),
        pytest.param(
            # Kyiv repeats 03:00-04:00 on 2027-10-31; the first 03:30 is 00:30 UTC.
            _kyiv_node(1, "weeks", _kyiv(2027, 10, 24, 3, 30)),
            [
                datetime(2027, 10, 24, 0, 30, tzinfo=UTC),
                datetime(2027, 10, 31, 0, 30, tzinfo=UTC),
                datetime(2027, 11, 7, 1, 30, tzinfo=UTC),
            ],
            id="dst-fall-back-runs-once-at-the-first-occurrence",
        ),
        pytest.param(
            # Starts in the second, repeated 03:30 of 2026-10-25 (+02:00). Later runs take
            # the first reading of 03:30; the start itself stays where it was set.
            _kyiv_node(1, "weeks", datetime(2026, 10, 25, 3, 30, tzinfo=KYIV, fold=1)),
            [
                datetime(2026, 10, 25, 1, 30, tzinfo=UTC),
                datetime(2026, 11, 1, 1, 30, tzinfo=UTC),
                datetime(2026, 11, 8, 1, 30, tzinfo=UTC),
            ],
            id="start-in-the-repeated-hour-of-a-fall-back-runs-at-the-start",
        ),
        pytest.param(
            _kyiv_node(1, "weeks", _kyiv(2026, 11, 25, 9, 0, 30, 500)),
            [
                _kyiv(2026, 11, 25, 9, 0, 30, 500),
                _kyiv(2026, 12, 2, 9, 0),
                _kyiv(2026, 12, 9, 9, 0),
            ],
            id="later-weekly-runs-fall-on-whole-minutes",
        ),
        pytest.param(
            _kyiv_node(1, "months", _kyiv(2026, 11, 25, 9, 0, 45)),
            [_kyiv(2026, 11, 25, 9, 0, 45), _kyiv(2026, 12, 25, 9, 0), _kyiv(2027, 1, 25, 9, 0)],
            id="later-monthly-runs-fall-on-whole-minutes",
        ),
        pytest.param(
            # 09:00 stays 09:00 local across the March change: UTC moves from 07:00 to 06:00.
            _kyiv_node(1, "months", _kyiv(2027, 2, 10, 9, 0)),
            [
                datetime(2027, 2, 10, 7, 0, tzinfo=UTC),
                datetime(2027, 3, 10, 7, 0, tzinfo=UTC),
                datetime(2027, 4, 10, 6, 0, tzinfo=UTC),
            ],
            id="monthly-keeps-wall-clock-time-across-dst",
        ),
    ],
)
def test_weeks_and_months_count_periods_from_the_start(node, expected):
    assert _fire_times(node, count=len(expected)) == expected


@pytest.mark.parametrize(
    ("node", "now", "expected"),
    [
        pytest.param(
            _kyiv_node(5, "months", _kyiv(2026, 11, 15, 9, 0)),
            _kyiv(2027, 5, 1),
            _kyiv(2027, 9, 15, 9, 0),
            id="months",
        ),
        pytest.param(
            _kyiv_node(2, "weeks", _kyiv(2026, 12, 28, 9, 0), weekdays=["mon"]),
            _kyiv(2027, 1, 5),
            _kyiv(2027, 1, 11, 9, 0),
            id="weeks",
        ),
        pytest.param(
            _kyiv_node(2, "weeks", _kyiv(2026, 12, 28, 9, 0), weekdays=["mon"]),
            _kyiv(2027, 1, 11, 9, 0, 1),
            _kyiv(2027, 1, 25, 9, 0),
            id="weeks-just-after-a-run",
        ),
    ],
)
def test_start_in_the_past_gives_the_next_run_on_the_anchored_grid(node, now, expected):
    trigger = build_trigger(node, KYIV)

    assert trigger.get_next_fire_time(None, now) == expected


@pytest.mark.parametrize(
    ("node", "expected"),
    [
        pytest.param(
            _kyiv_node(
                5,
                "months",
                _kyiv(2026, 11, 15, 9, 0),
                end_type="on_date",
                end_date_time=_kyiv(2027, 9, 15, 9, 0),
            ),
            [_kyiv(2026, 11, 15, 9, 0), _kyiv(2027, 4, 15, 9, 0), _kyiv(2027, 9, 15, 9, 0)],
            id="months-end-on-a-run-keeps-it",
        ),
        pytest.param(
            _kyiv_node(
                2,
                "weeks",
                _kyiv(2026, 12, 28, 9, 0),
                weekdays=["mon"],
                end_type="on_date",
                end_date_time=_kyiv(2027, 1, 25, 8, 59),
            ),
            [_kyiv(2026, 12, 28, 9, 0), _kyiv(2027, 1, 11, 9, 0)],
            id="weeks-end-before-a-run-drops-it",
        ),
    ],
)
def test_end_date_stops_the_schedule(node, expected):
    assert _fire_times(node, count=10) == expected
