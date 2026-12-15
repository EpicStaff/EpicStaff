"""The spend job: copies each organisation's daily per-source spend from Redis to
``OrganizationSpend`` as absolute values, re-seeds the Redis counters from Postgres after a
Redis wipe (one host at a time), and re-copies every organisation's limits from Postgres to
Redis on every run. A saved day never goes down."""

from contextlib import suppress
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import patch

import fakeredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from rbac.models import Organization, OrganizationConfig
from tables.services.spend.job import ORG_SPEND_SEEDING_KEY, run_spend_job

# Just after midnight: yesterday's spend may still be in Redis and not yet in Postgres.
NOW = datetime(2026, 12, 9, 0, 0, 30, tzinfo=UTC)
TODAY = date(2026, 12, 9)
YESTERDAY = date(2026, 12, 8)
SEEDED_MARKER = "org-spend:seeded"
PERIOD_KEYS = ("day:2026-12-09", "week:2026-W50", "month:2026-12", "year:2026")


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
    # Still in Redis (its hash lives three days), e.g. after the job was down for a day.
    redis.hset(_key(org, "day:2026-12-07:by_source"), mapping={"agent": "0.75"})
    # An earlier run saved less of yesterday than Redis now holds.
    _add_rows(org, {(YESTERDAY, "agent"): Decimal("2.0")})

    run_spend_job(redis, now=NOW)
    run_spend_job(redis, now=NOW)

    assert _stored_rows(org) == {
        (TODAY, "agent"): Decimal("1.25"),
        (TODAY, "classification"): Decimal("0.5"),
        (YESTERDAY, "agent"): Decimal("3.0"),
        (date(2026, 12, 7), "agent"): Decimal("0.75"),
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "seeded",
    [
        pytest.param(False, id="after a wipe, with the re-seed"),
        # E.g. the database was restored under a live Redis: no re-seed happens.
        pytest.param(True, id="on an ordinary run"),
    ],
)
def test_job_copies_the_limits_from_the_organisation_config_to_redis(redis, org, seeded):
    if seeded:
        redis.set(SEEDED_MARKER, "1")
    OrganizationConfig.objects.create(
        org=org, spend_limit_day_usd=Decimal("50.00"), spend_limit_year_usd=Decimal("9000.00")
    )
    # A stale copy that disagrees with the config: a limit since removed, and an old value.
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


@pytest.mark.django_db
def test_job_never_lowers_the_saved_spend_of_a_day(redis, org):
    redis.set(SEEDED_MARKER, "1")
    # Postgres already holds more of the day than Redis, e.g. a counter lost and not re-seeded yet.
    _add_rows(org, {(TODAY, "agent"): Decimal("5.00")})
    redis.hset(_key(org, "day:2026-12-09:by_source"), mapping={"agent": "1.0", "classification": "0.5"})

    run_spend_job(redis, now=NOW)

    assert _stored_rows(org) == {(TODAY, "agent"): Decimal("5.00"), (TODAY, "classification"): Decimal("0.5")}


@pytest.mark.django_db
def test_job_leaves_a_day_whose_spend_did_not_change_untouched(redis, org):
    from tables.models import OrganizationSpend

    redis.set(SEEDED_MARKER, "1")
    redis.hset(_key(org, "day:2026-12-09:by_source"), mapping={"agent": "1.25"})
    run_spend_job(redis, now=NOW)
    first_saved_at = OrganizationSpend.objects.get(org=org, day=TODAY).updated_at

    run_spend_job(redis, now=NOW)

    assert OrganizationSpend.objects.get(org=org, day=TODAY).updated_at == first_saved_at


@pytest.mark.django_db
def test_no_host_saves_spend_while_another_host_is_re_seeding(redis, org):
    # Redis was wiped and another host claimed the re-seed but has not finished it: Redis holds
    # only the spend recorded since the wipe, which the re-seed will add Postgres's on top of.
    redis.set(ORG_SPEND_SEEDING_KEY, "1", ex=300)
    redis.hset(_key(org, "day:2026-12-09:by_source"), mapping={"agent": "1.0"})

    run_spend_job(redis, now=NOW)

    assert _stored_rows(org) == {}
    assert not redis.exists(SEEDED_MARKER)


@pytest.mark.django_db
def test_two_runs_after_a_wipe_raise_the_counters_once(redis, org):
    now = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    _add_rows(org, {(TODAY, "agent"): Decimal("5.00")})

    run_spend_job(redis, now=now)
    run_spend_job(redis, now=now)

    assert {period: _counter(redis, _key(org, period)) for period in PERIOD_KEYS} == {
        period: pytest.approx(5.0) for period in PERIOD_KEYS
    }


@pytest.mark.django_db
def test_a_failed_re_seed_lets_the_next_run_re_seed(redis, org):
    now = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    _add_rows(org, {(TODAY, "agent"): Decimal("5.00")})

    def failing_pipeline(*args, **kwargs):
        pipeline = fakeredis.FakeRedis.pipeline(redis, *args, **kwargs)

        def execute(*_args, **_kwargs):
            raise RedisConnectionError("Redis went away")

        pipeline.execute = execute
        return pipeline

    # Raised or logged: either way the failed run must not hold on to the re-seed.
    with patch.object(redis, "pipeline", side_effect=failing_pipeline), suppress(RedisConnectionError):
        run_spend_job(redis, now=now)
    # Nothing was added by the failed run; the next one must not wait for a stale claim.
    run_spend_job(redis, now=now)

    assert {period: _counter(redis, _key(org, period)) for period in PERIOD_KEYS} == {
        period: pytest.approx(5.0) for period in PERIOD_KEYS
    }
    assert redis.exists(SEEDED_MARKER)
