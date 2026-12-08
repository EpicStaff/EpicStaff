"""The spend job: copies each organisation's daily per-source spend from Redis to
``OrganizationSpend`` as absolute values, re-seeds the Redis counters from Postgres after a
Redis wipe, and re-copies the limits to Redis."""

from datetime import UTC, date, datetime
from decimal import Decimal

import fakeredis
import pytest

from rbac.models import Organization, OrganizationConfig
from tables.services.spend.job import run_spend_job

# Just after midnight: yesterday's spend may still be in Redis and not yet in Postgres.
NOW = datetime(2026, 12, 9, 0, 0, 30, tzinfo=UTC)
TODAY = date(2026, 12, 9)
YESTERDAY = date(2026, 12, 8)
SEEDED_MARKER = "org-spend:seeded"


@pytest.fixture
def redis():
    # The client Django uses everywhere: RedisService's, without decoded responses.
    return fakeredis.FakeRedis(server=fakeredis.FakeServer())


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Spending org")


def _key(org, suffix: str) -> str:
    return f"org:{org.id}:spend:{suffix}"


def _stored_rows(org) -> dict:
    from tables.models import OrganizationSpend

    return {
        (row.day, row.source): row.spent_usd
        for row in OrganizationSpend.objects.filter(org=org)
    }


def _add_rows(org, rows: dict) -> None:
    from tables.models import OrganizationSpend

    for (day, source), spent in rows.items():
        OrganizationSpend.objects.create(org=org, day=day, source=source, spent_usd=spent)


def _counter(redis, key: str) -> float:
    return float(redis.get(key) or 0)


@pytest.mark.django_db
def test_job_writes_daily_spend_per_source_as_absolute_values(redis, org):
    redis.set(SEEDED_MARKER, "1")
    redis.hset(_key(org, "day:2026-12-09:by_source"), mapping={"agent": "1.25", "classification": "0.5"})
    redis.hset(_key(org, "day:2026-12-08:by_source"), mapping={"agent": "3.0"})
    # An earlier run saved less of yesterday than Redis now holds.
    _add_rows(org, {(YESTERDAY, "agent"): Decimal("2.0")})

    run_spend_job(redis, now=NOW)
    run_spend_job(redis, now=NOW)

    assert _stored_rows(org) == {
        (TODAY, "agent"): Decimal("1.25"),
        (TODAY, "classification"): Decimal("0.5"),
        (YESTERDAY, "agent"): Decimal("3.0"),
    }


@pytest.mark.django_db
def test_job_rewrites_the_limits_in_redis_from_the_organisation_config(redis, org):
    redis.set(SEEDED_MARKER, "1")
    OrganizationConfig.objects.create(
        org=org, spend_limit_day_usd=Decimal("50.00"), spend_limit_year_usd=Decimal("9000.00")
    )
    # Stale: a limit since removed, and an old value.
    redis.hset(_key(org, "limits"), mapping={"day": "10.00", "week": "5.00"})

    run_spend_job(redis, now=NOW)

    stored = redis.hgetall(_key(org, "limits"))
    assert {field.decode(): Decimal(value.decode()) for field, value in stored.items()} == {
        "day": Decimal("50.00"),
        "year": Decimal("9000.00"),
    }


@pytest.mark.django_db
def test_job_reseeds_redis_from_postgres_after_a_wipe_before_it_writes(redis, org):
    now = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    _add_rows(
        org,
        {
            (date(2025, 12, 31), "agent"): Decimal("100.00"),  # last year
            (date(2026, 11, 30), "agent"): Decimal("7.00"),  # last month, week 49
            (date(2026, 12, 1), "agent"): Decimal("3.00"),  # this month, week 49
            (date(2026, 12, 7), "classification"): Decimal("4.00"),  # this week
            (YESTERDAY, "agent"): Decimal("2.00"),
            (TODAY, "agent"): Decimal("5.00"),
        },
    )
    # Redis was wiped (no marker); since then one call cost 1.00.
    for period_key in ("day:2026-12-09", "week:2026-W50", "month:2026-12", "year:2026"):
        redis.set(_key(org, period_key), "1.0")
    redis.hset(_key(org, "day:2026-12-09:by_source"), mapping={"agent": "1.0"})

    run_spend_job(redis, now=now)

    assert {
        period: _counter(redis, _key(org, period))
        for period in ("day:2026-12-09", "week:2026-W50", "month:2026-12", "year:2026")
    } == {
        "day:2026-12-09": pytest.approx(6.0),
        "week:2026-W50": pytest.approx(12.0),
        "month:2026-12": pytest.approx(15.0),
        "year:2026": pytest.approx(22.0),
    }
    assert redis.exists(SEEDED_MARKER)
    rows = _stored_rows(org)
    assert (rows[(TODAY, "agent")], rows[(YESTERDAY, "agent")]) == (Decimal("6.00"), Decimal("2.00"))
