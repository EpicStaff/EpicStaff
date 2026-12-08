"""An organisation's spend in each current period, read live from the Redis ledger."""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from redis.exceptions import RedisError
from src.shared.redis_keys import SPEND_PERIODS, org_spend_period_key, period_bounds
from src.shared.spend import counter_usd
from utils.exceptions import CustomAPIExeption

WARNING_FRACTION = Decimal("0.8")
_FRACTION_QUANTUM = Decimal("0.0001")


class SpendUnavailableError(CustomAPIExeption):
    status_code = 503
    default_code = "spend_unavailable"
    default_detail = "The organization's spend cannot be read right now. Try again shortly."


def _state(spent_usd: Decimal, limit_usd: Decimal | None) -> str:
    if limit_usd is None:
        return "none"
    if spent_usd >= limit_usd:
        return "reached"
    if spent_usd >= limit_usd * WARNING_FRACTION:
        return "warning"
    return "ok"


def period_summary(
    redis, *, org_id: int, limits: dict[str, Decimal | None], now: datetime
) -> list[dict]:
    """Return the organisation's day, week, month and year: bounds, spend, limit and state.

    Args:
        limits: The organisation's limit per period; None means no limit.
        now: An aware datetime; picks the current periods.

    Raises:
        SpendUnavailableError: Redis could not be read.
    """
    try:
        counters = redis.mget(
            [org_spend_period_key(org_id, period, now) for period in SPEND_PERIODS]
        )
    except RedisError as error:
        raise SpendUnavailableError() from error

    summary = []
    for period, counter in zip(SPEND_PERIODS, counters, strict=True):
        starts_at, resets_at = period_bounds(period, now)
        spent_usd = counter_usd(counter)
        limit_usd = limits[period]
        used_fraction = (
            None
            if limit_usd is None
            else float((spent_usd / limit_usd).quantize(_FRACTION_QUANTUM, ROUND_HALF_UP))
        )
        summary.append(
            {
                "period": period,
                "starts_at": starts_at,
                "resets_at": resets_at,
                "spent_usd": spent_usd,
                "limit_usd": limit_usd,
                "used_fraction": used_fraction,
                "state": _state(spent_usd, limit_usd),
            }
        )
    return summary
