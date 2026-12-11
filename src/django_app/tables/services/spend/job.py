"""Flush the organisations' live spend from Redis to Postgres, re-seeding Redis after a wipe."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.db import connection
from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from rbac.models import Organization
from redis.exceptions import WatchError
from src.shared.redis_keys import (
    ORG_SPEND_BY_SOURCE_TTL_SECONDS,
    ORG_SPEND_PERIOD_TTL_SECONDS,
    ORG_SPEND_SEEDED_KEY,
    SPEND_PERIODS,
    org_spend_by_source_key,
    org_spend_period_key,
    period_bounds,
)
from src.shared.spend import counter_usd
from tables.models import OrganizationSpend
from tables.services.spend.limits import queue_all_limits
from utils.logger import logger

ORG_SPEND_SEEDING_KEY = "org-spend:seeding"
"""Claimed by the one host re-seeding Redis; `ORG_SPEND_SEEDED_KEY` is set only once it is done."""

# Far longer than a re-seed takes, so a host that died while seeding frees the claim.
SEEDING_CLAIM_SECONDS = 300

# Every day whose per-source hash can still be in Redis.
FLUSHED_DAY_COUNT = ORG_SPEND_BY_SOURCE_TTL_SECONDS // (24 * 60 * 60)

_HGETALL_CHUNK_SIZE = 500

# One statement per flush. Joined to the organisations, so the spend of an organisation
# deleted since it was recorded is skipped. Never lowers a saved day: a by-source hash that
# lost spend (a Redis wipe or an expired hash) must not overwrite what Postgres holds.
_UPSERT_SQL = f"""
INSERT INTO {OrganizationSpend._meta.db_table} (org_id, day, source, spent_usd, updated_at)
SELECT incoming.org_id, incoming.day, incoming.source, incoming.spent_usd, %s
FROM unnest(%s::bigint[], %s::date[], %s::varchar[], %s::numeric[])
    AS incoming (org_id, day, source, spent_usd)
JOIN {Organization._meta.db_table} AS organization ON organization.id = incoming.org_id
ON CONFLICT (org_id, day, source) DO UPDATE
SET spent_usd = EXCLUDED.spent_usd, updated_at = EXCLUDED.updated_at
WHERE {OrganizationSpend._meta.db_table}.spent_usd < EXCLUDED.spent_usd
"""


def run_spend_job(redis, now: datetime) -> None:
    """Run one spend job pass: re-seed Redis if it was wiped, save the daily spend, copy the limits.

    1. A missing `ORG_SPEND_SEEDED_KEY` means Redis lost the counters. The host that claims
       `ORG_SPEND_SEEDING_KEY` raises every period counter and the per-source hashes of the
       last `FLUSHED_DAY_COUNT` days by what Postgres holds, so spend recorded since the
       wipe is kept on top, and copies every organisation's limits back. Hosts that do not
       hold the claim save nothing until the marker is back.
    2. The per-source hashes of the last `FLUSHED_DAY_COUNT` days (UTC) are saved to
       `OrganizationSpend`. A saved day only ever rises, so a repeated or overlapping run
       never counts twice, and the last minutes of a day are saved by the first runs after
       midnight.
    3. Every organisation's limits are copied from `OrganizationConfig` to Redis again, so
       the limits the ledger enforces follow the database within one run, also when the
       database changed under a live Redis (a restored backup). A limit saved during a run
       can be overwritten with the old value, and the next run corrects it.

    Args:
        redis: A synchronous `redis.Redis` client.
        now: An aware datetime; picks the days and the current periods.
    """
    if not redis.exists(ORG_SPEND_SEEDED_KEY) and not _reseed_if_claimed(redis, now):
        return
    _save_daily_spend(redis, now)
    _copy_limits(redis)


def _copy_limits(redis) -> None:
    with redis.pipeline(transaction=True) as pipeline:
        queue_all_limits(pipeline)
        pipeline.execute()


def _flushed_days(now: datetime) -> list[date]:
    today = period_bounds("day", now)[0].date()
    return [today - timedelta(days=offset) for offset in range(FLUSHED_DAY_COUNT)]


def _reseed_if_claimed(redis, now: datetime) -> bool:
    """Re-seed Redis if this host wins the claim; return whether Redis is seeded now."""
    if not redis.set(ORG_SPEND_SEEDING_KEY, "1", nx=True, ex=SEEDING_CLAIM_SECONDS):
        logger.info("Another host is re-seeding the spend counters; saving no spend this run")
        return False
    try:
        _reseed(redis, now)
    finally:
        redis.delete(ORG_SPEND_SEEDING_KEY)
    return True


def _reseed(redis, now: datetime) -> None:
    period_starts = {period: period_bounds(period, now)[0].date() for period in SPEND_PERIODS}
    tomorrow = period_bounds("day", now)[1].date()
    zero = Value(Decimal(0), output_field=DecimalField(max_digits=16, decimal_places=6))
    # A week can start in the previous year; every other period starts within the year.
    totals = (
        OrganizationSpend.objects.filter(
            day__gte=min(period_starts["week"], period_starts["year"]), day__lt=tomorrow
        )
        .values("org_id")
        .annotate(
            **{
                f"{period}_total": Coalesce(Sum("spent_usd", filter=Q(day__gte=starts_on)), zero)
                for period, starts_on in period_starts.items()
            }
        )
    )
    day_rows = OrganizationSpend.objects.filter(day__in=_flushed_days(now)).values_list(
        "org_id", "day", "source", "spent_usd"
    )

    with redis.pipeline(transaction=True) as pipeline:
        # Watched, so a host whose claim expired mid-seed cannot add the totals a second time.
        pipeline.watch(ORG_SPEND_SEEDED_KEY)
        if pipeline.exists(ORG_SPEND_SEEDED_KEY):
            return
        pipeline.multi()
        for org_totals in totals:
            for period in SPEND_PERIODS:
                key = org_spend_period_key(org_totals["org_id"], period, now)
                pipeline.incrbyfloat(key, float(org_totals[f"{period}_total"]))
                pipeline.expire(key, ORG_SPEND_PERIOD_TTL_SECONDS[period])
        for org_id, day, source, spent_usd in day_rows:
            key = org_spend_by_source_key(org_id, day)
            pipeline.hincrbyfloat(key, source, float(spent_usd))
            pipeline.expire(key, ORG_SPEND_BY_SOURCE_TTL_SECONDS)
        queue_all_limits(pipeline)
        pipeline.set(ORG_SPEND_SEEDED_KEY, "1")
        try:
            pipeline.execute()
        except WatchError:
            logger.info("Another host re-seeded the spend counters first")
            return
    logger.info("Re-seeded the organisations' spend counters in Redis from Postgres")


def _org_id(key: bytes) -> int | None:
    try:
        return int(key.split(b":")[1])
    except ValueError:
        logger.warning("Skipped spend hash {}: its organisation id is not an integer", key)
        return None


def _save_daily_spend(redis, now: datetime) -> None:
    keys = []
    for day in _flushed_days(now):
        # Every organisation's hash of that day: org:{id}:spend:day:{YYYY-MM-DD}:by_source.
        # A set: SCAN may return a key more than once, and the upsert takes each row once.
        for key in set(redis.scan_iter(match=org_spend_by_source_key("*", day), count=1000)):
            org_id = _org_id(key)
            if org_id is not None:
                keys.append((org_id, day, key))

    org_ids, days, sources, amounts = [], [], [], []
    for chunk_start in range(0, len(keys), _HGETALL_CHUNK_SIZE):
        chunk = keys[chunk_start : chunk_start + _HGETALL_CHUNK_SIZE]
        with redis.pipeline(transaction=False) as pipeline:
            for _, _, key in chunk:
                pipeline.hgetall(key)
            hashes = pipeline.execute()
        for (org_id, day, _), spent_by_source in zip(chunk, hashes, strict=True):
            for source, spent in spent_by_source.items():
                org_ids.append(org_id)
                days.append(day)
                sources.append(source.decode())
                amounts.append(counter_usd(spent))
    if not org_ids:
        return
    with connection.cursor() as cursor:
        cursor.execute(_UPSERT_SQL, [now, org_ids, days, sources, amounts])
