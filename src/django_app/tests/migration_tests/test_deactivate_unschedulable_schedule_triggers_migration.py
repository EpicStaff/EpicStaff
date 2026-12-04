"""tables 0301 deactivates over-limit repeat schedules and re-dates week and month ones.

Invariants: an active repeat node above its unit's limit ends inactive with no next run;
an active week or month node gets the next run of the start-anchored trigger the manager
now fires; a once node, another unit and an already inactive node are left as they were.
"""

import importlib
from datetime import UTC, datetime

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = ("tables", "0300_clamp_chunk_overlap_to_half_size")
AFTER = ("tables", "0301_deactivate_unschedulable_schedule_triggers")

NEXT_RUN = datetime(2030, 1, 1, 9, 0, tzinfo=UTC)
# The migration recomputes next runs from the wall clock; tests pin it here.
MIGRATION_NOW = datetime(2027, 2, 1, 12, 0, tzinfo=UTC)


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return MIGRATION_NOW.astimezone(tz) if tz else MIGRATION_NOW.replace(tzinfo=None)


def _migrate(target):
    MigrationExecutor(connection).migrate([target])
    return MigrationExecutor(connection).loader.project_state([target]).apps


@pytest.fixture
def restore_latest_schema():
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.fixture
def frozen_migration_clock(monkeypatch):
    migration_module = importlib.import_module("tables.migrations." + AFTER[1])
    monkeypatch.setattr(migration_module, "datetime", _FrozenDatetime)


@pytest.fixture
def nodes_before(restore_latest_schema, frozen_migration_clock):
    before_apps = _migrate(BEFORE)
    organization = before_apps.get_model("rbac", "Organization").objects.create(
        name="unschedulable-schedules"
    )
    graph = before_apps.get_model("tables", "Graph").objects.create(name="g", org=organization)
    node_model = before_apps.get_model("tables", "ScheduleTriggerNode")

    def node(
        name,
        *,
        is_active=True,
        run_mode="repeat",
        every=None,
        unit=None,
        start=NEXT_RUN,
        weekdays=None,
        max_runs=None,
        current_runs=0,
    ):
        return node_model.objects.create(
            graph=graph,
            node_name=name,
            is_active=is_active,
            run_mode=run_mode,
            timezone="UTC",
            start_date_time=start,
            next_run_date_time=NEXT_RUN if is_active else None,
            every=every,
            unit=unit,
            weekdays=weekdays,
            end_type="after_n_runs" if max_runs is not None else "never",
            max_runs=max_runs,
            current_runs=current_runs,
        ).pk

    return {
        "months_13": node("months-13", every=13, unit="months"),
        "months_at_limit": node("months-12", every=12, unit="months"),
        "days_huge": node("days-huge", every=1_000_000_000, unit="days"),
        "weeks_at_limit": node("weeks-52", every=52, unit="weeks"),
        "seconds_at_limit": node("seconds-year", every=31_536_000, unit="seconds"),
        "once": node("once", run_mode="once"),
        "inactive_months_13": node("inactive", is_active=False, every=13, unit="months"),
        # Stored NEXT_RUN stands in for the date the old calendar-numbered cron worked out.
        "every_5_months": node(
            "5-months", every=5, unit="months", start=datetime(2026, 11, 15, 9, 0, tzinfo=UTC)
        ),
        "every_2_weeks": node(
            "2-weeks",
            every=2,
            unit="weeks",
            weekdays=["mon"],
            start=datetime(2026, 12, 28, 9, 0, tzinfo=UTC),
        ),
        "monthly_on_31": node(
            "monthly-31", every=1, unit="months", start=datetime(2026, 10, 31, 9, 0, tzinfo=UTC)
        ),
        "weekly_runs_used_up": node(
            "runs-used-up",
            every=1,
            unit="weeks",
            start=datetime(2026, 12, 28, 9, 0, tzinfo=UTC),
            max_runs=3,
            current_runs=3,
        ),
        "every_2_days": node(
            "2-days", every=2, unit="days", start=datetime(2026, 11, 15, 9, 0, tzinfo=UTC)
        ),
    }


def _stored(apps, pk):
    node = apps.get_model("tables", "ScheduleTriggerNode").objects.get(pk=pk)
    return node.is_active, node.next_run_date_time


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("key", ["months_13", "days_huge"])
def test_an_active_node_beyond_the_limit_is_deactivated(nodes_before, key):
    after_apps = _migrate(AFTER)

    assert _stored(after_apps, nodes_before[key]) == (False, None)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("key", "expected"),
    [
        pytest.param("months_at_limit", (True, NEXT_RUN), id="months-at-limit"),
        pytest.param("weeks_at_limit", (True, NEXT_RUN), id="weeks-at-limit"),
        pytest.param("seconds_at_limit", (True, NEXT_RUN), id="seconds-at-limit"),
        pytest.param("once", (True, NEXT_RUN), id="once"),
        pytest.param("inactive_months_13", (False, None), id="already-inactive"),
        pytest.param("every_2_days", (True, NEXT_RUN), id="days-not-recomputed"),
    ],
)
def test_other_nodes_are_left_as_they_were(nodes_before, key, expected):
    after_apps = _migrate(AFTER)

    assert _stored(after_apps, nodes_before[key]) == expected


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("key", "expected_next_run"),
    [
        # Not 2027-06-15, which the calendar-numbered `*/5` cron gave after its January reset.
        pytest.param(
            "every_5_months", datetime(2027, 4, 15, 9, 0, tzinfo=UTC), id="every-5-months"
        ),
        pytest.param("every_2_weeks", datetime(2027, 2, 8, 9, 0, tzinfo=UTC), id="every-2-weeks"),
        pytest.param(
            "monthly_on_31", datetime(2027, 2, 28, 9, 0, tzinfo=UTC), id="day-31-in-february"
        ),
        pytest.param("weekly_runs_used_up", None, id="run-quota-used-up"),
    ],
)
def test_active_week_and_month_nodes_get_the_anchored_next_run(
    nodes_before, key, expected_next_run
):
    after_apps = _migrate(AFTER)

    assert _stored(after_apps, nodes_before[key]) == (True, expected_next_run)
