"""Flush the organisations' live spend from Redis to Postgres, re-seeding Redis after a wipe."""

from datetime import date, datetime, timedelta

from django.db.models import Sum
from rbac.models import Organization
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
from tables.services.spend.limits import sync_all_limits
from utils.logger import logger


def run_spend_job(redis, now: datetime) -> None:
    """Run one spend job pass: re-seed Redis if it was wiped, save daily spend, re-copy the limits.

    1. A missing `ORG_SPEND_SEEDED_KEY` means Redis lost the counters: every period counter
       and the per-source hashes of today and yesterday are raised by what Postgres holds,
       so spend recorded since the wipe is kept on top.
    2. The per-source hashes of today and yesterday (UTC) are saved to `OrganizationSpend`
       as absolute values, so a repeated or overlapping run never counts twice, and the
       last minute of yesterday is saved by the first run after midnight.
    3. Every organisation's limits are copied to Redis again.

    Args:
        redis: A synchronous `redis.Redis` client.
        now: An aware datetime; picks today and the current periods.
    """
    # Claimed before seeding, so two hosts that both find it missing do not both add.
    if redis.set(ORG_SPEND_SEEDED_KEY, "1", nx=True):
        try:
            _reseed(redis, now)
        except Exception:
            # Nothing was added (the Redis writes are one MULTI, last): let the next run seed.
            redis.delete(ORG_SPEND_SEEDED_KEY)
            raise
    _save_daily_spend(redis, now)
    sync_all_limits(redis)


def _days(now: datetime) -> tuple[date, date]:
    today = period_bounds("day", now)[0].date()
    return today, today - timedelta(days=1)


def _reseed(redis, now: datetime) -> None:
    totals_by_period = {}
    for period in SPEND_PERIODS:
        starts_at, resets_at = period_bounds(period, now)
        totals_by_period[period] = (
            OrganizationSpend.objects.filter(day__gte=starts_at.date(), day__lt=resets_at.date())
            .values_list("org_id")
            .annotate(total=Sum("spent_usd"))
        )
    today, yesterday = _days(now)
    day_rows = OrganizationSpend.objects.filter(day__in=(today, yesterday)).values_list(
        "org_id", "day", "source", "spent_usd"
    )

    with redis.pipeline(transaction=True) as pipeline:
        for period, totals in totals_by_period.items():
            for org_id, total in totals:
                key = org_spend_period_key(org_id, period, now)
                pipeline.incrbyfloat(key, float(total))
                pipeline.expire(key, ORG_SPEND_PERIOD_TTL_SECONDS[period])
        for org_id, day, source, spent_usd in day_rows:
            key = org_spend_by_source_key(org_id, day)
            pipeline.hincrbyfloat(key, source, float(spent_usd))
            pipeline.expire(key, ORG_SPEND_BY_SOURCE_TTL_SECONDS)
        pipeline.execute()
    logger.info("Re-seeded the organisations' spend counters in Redis from Postgres")


def _save_daily_spend(redis, now: datetime) -> None:
    rows = []
    for day in _days(now):
        # Every organisation's hash of that day: org:{id}:spend:day:{YYYY-MM-DD}:by_source.
        pattern = org_spend_by_source_key("*", day)
        for key in redis.scan_iter(match=pattern, count=1000):
            org_id = int(key.split(b":")[1])
            for source, spent in redis.hgetall(key).items():
                rows.append(
                    OrganizationSpend(
                        org_id=org_id, day=day, source=source.decode(), spent_usd=counter_usd(spent)
                    )
                )
    if not rows:
        return
    # An organisation deleted since its spend was recorded has no row to save it under.
    existing_org_ids = set(
        Organization.objects.filter(pk__in={row.org_id for row in rows}).values_list(
            "pk", flat=True
        )
    )
    OrganizationSpend.objects.bulk_create(
        [row for row in rows if row.org_id in existing_org_ids],
        update_conflicts=True,
        unique_fields=["org", "day", "source"],
        update_fields=["spent_usd", "updated_at"],
    )
