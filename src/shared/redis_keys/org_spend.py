"""Redis keys and calendar periods of an organisation's live LLM spend.

All periods are calendar periods in UTC; a week starts on Monday (ISO week).
"""

from datetime import UTC, date, datetime, timedelta

SPEND_PERIODS = ("day", "week", "month", "year")
"""Every spend period, shortest first."""

ORG_SPEND_PERIOD_TTL_SECONDS = {
    "day": 3 * 24 * 60 * 60,
    "week": 15 * 24 * 60 * 60,
    "month": 63 * 24 * 60 * 60,
    "year": 400 * 24 * 60 * 60,
}
"""Long enough for the period to end and the flush job to save it to Postgres."""

ORG_SPEND_BY_SOURCE_TTL_SECONDS = ORG_SPEND_PERIOD_TTL_SECONDS["day"]

ORG_SPEND_SEEDED_KEY = "org-spend:seeded"
"""Set once the period counters were re-seeded from Postgres; missing after a Redis wipe."""


def period_key(period: str, now: datetime) -> str:
    """Return the key part naming the ``period`` that contains ``now``.

    ``day`` → ``2026-12-07``, ``week`` → ``2026-W50`` (ISO week-numbering year, so
    1 January can belong to the previous year's last week), ``month`` → ``2026-12``,
    ``year`` → ``2026``.
    """
    now = now.astimezone(UTC)
    if period == "week":
        iso_year, iso_week, _ = now.isocalendar()
        return f"{iso_year}-W{iso_week:02d}"
    return now.strftime({"day": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}[period])


def period_bounds(period: str, now: datetime) -> tuple[datetime, datetime]:
    """Return ``(starts_at, resets_at)`` of the ``period`` containing ``now``, both UTC midnights."""
    now = now.astimezone(UTC)
    day_start = datetime(now.year, now.month, now.day, tzinfo=UTC)
    if period == "day":
        return day_start, day_start + timedelta(days=1)
    if period == "week":
        week_start = day_start - timedelta(days=now.weekday())
        return week_start, week_start + timedelta(days=7)
    if period == "month":
        next_month = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
        return datetime(now.year, now.month, 1, tzinfo=UTC), datetime(*next_month, 1, tzinfo=UTC)
    return datetime(now.year, 1, 1, tzinfo=UTC), datetime(now.year + 1, 1, 1, tzinfo=UTC)


def org_spend_period_key(org_id: int, period: str, now: datetime) -> str:
    """Name of the string counter holding the organisation's USD spend in the period containing ``now``."""
    return f"org:{org_id}:spend:{period}:{period_key(period, now)}"


def org_spend_by_source_key(org_id: int, day: date) -> str:
    """Name of the hash holding the organisation's USD spend on ``day`` (UTC) per spend source."""
    return f"org:{org_id}:spend:day:{day.strftime('%Y-%m-%d')}:by_source"


def org_spend_limits_key(org_id: int) -> str:
    """Name of the hash of the organisation's USD limits: period → decimal string.

    Django copies the limits here; an absent field (or hash) means no limit for that period.
    """
    return f"org:{org_id}:spend:limits"
