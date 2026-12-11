"""Live spend ledger in Redis: ``check`` before an LLM call, ``record`` after it.

Every service that makes LLM calls goes through this module, so the organisation's
period counters and the session's running total in ``session:{id}:token_usage`` grow
after every call, while the work is still running. The ledger never breaks the call
around it: a Redis error is logged, ``record`` drops the usage and ``check`` allows
the call.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from loguru import logger
from redis.exceptions import RedisError

from ..redis_keys.org_spend import (
    ORG_SPEND_BY_SOURCE_TTL_SECONDS,
    ORG_SPEND_PERIOD_TTL_SECONDS,
    SPEND_PERIODS,
    org_spend_by_source_key,
    org_spend_limits_key,
    org_spend_period_key,
    period_bounds,
)
from ..redis_keys.session_token_usage import (
    SESSION_TOKEN_USAGE_TTL_SECONDS,
    session_token_usage_key,
)
from .errors import SpendLimitReached, TokenBudgetReached

if TYPE_CHECKING:
    from ..models.sessions import TokenUsage

_SESSION_TOKEN_FIELDS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "cached_prompt_tokens",
    "cache_write_prompt_tokens",
)
_SESSION_COST_FIELD = "total_cost_usd"
_SESSION_REQUESTS_FIELD = "successful_requests"
_SPEND_QUANTUM = Decimal("0.000001")


class SpendSource(StrEnum):
    AGENT = "agent"
    CLASSIFICATION = "classification"
    KNOWLEDGE_INDEXING = "knowledge_indexing"
    KNOWLEDGE_SEARCH = "knowledge_search"
    FLOW_ASSISTANT = "flow_assistant"
    REALTIME = "realtime"


def counter_usd(value: str | bytes | float | None) -> Decimal:
    """Return a Redis spend counter value as USD, rounded half up to 6 decimal places.

    Accepts what either kind of Redis client returns (``str`` or ``bytes``); a missing
    counter is 0.
    """
    if value is None:
        return Decimal(0).quantize(_SPEND_QUANTUM)
    if isinstance(value, bytes):
        value = value.decode()
    return Decimal(str(value)).quantize(_SPEND_QUANTUM, ROUND_HALF_UP)


def _text(value: str | bytes) -> str:
    return value.decode() if isinstance(value, bytes) else value


def _queue_session_usage(pipeline, session_id: int, usage: TokenUsage) -> None:
    key = session_token_usage_key(session_id)
    for field in _SESSION_TOKEN_FIELDS:
        pipeline.hincrby(key, field, getattr(usage, field))
    pipeline.hincrbyfloat(key, _SESSION_COST_FIELD, usage.total_cost_usd)
    pipeline.hincrby(key, _SESSION_REQUESTS_FIELD, 1)
    pipeline.expire(key, SESSION_TOKEN_USAGE_TTL_SECONDS)


def _queue_org_spend(
    pipeline, org_id: int, cost_usd: float, source: SpendSource, now: datetime
) -> None:
    for period in SPEND_PERIODS:
        key = org_spend_period_key(org_id, period, now)
        pipeline.incrbyfloat(key, cost_usd)
        pipeline.expire(key, ORG_SPEND_PERIOD_TTL_SECONDS[period])
    by_source_key = org_spend_by_source_key(org_id, now.astimezone(UTC))
    pipeline.hincrbyfloat(by_source_key, str(source), cost_usd)
    pipeline.expire(by_source_key, ORG_SPEND_BY_SOURCE_TTL_SECONDS)


def _queue_record(
    pipeline,
    *,
    org_id: int | None,
    usage: TokenUsage,
    source: SpendSource,
    session_id: int | None,
    now: datetime | None,
) -> bool:
    """Queue the writes of one ``record`` call; return whether anything was queued."""
    queued = False
    if session_id is not None:
        _queue_session_usage(pipeline, session_id, usage)
        queued = True
    # An unpriced call costs nothing: its tokens count for the session only.
    if org_id is not None and usage.total_cost_usd > 0:
        _queue_org_spend(pipeline, org_id, usage.total_cost_usd, source, now or datetime.now(UTC))
        queued = True
    return queued


def _queue_check_reads(
    pipeline, *, org_id: int | None, session_id: int | None, now: datetime
) -> None:
    """Queue the reads of one ``check`` call, in the order ``_raise_if_refused`` unpacks them."""
    if session_id is not None:
        pipeline.hget(session_token_usage_key(session_id), "total_tokens")
    if org_id is not None:
        pipeline.hgetall(org_spend_limits_key(org_id))
        pipeline.mget([org_spend_period_key(org_id, period, now) for period in SPEND_PERIODS])


def _raise_if_refused(
    replies: list,
    *,
    org_id: int | None,
    session_id: int | None,
    token_budget: int | None,
    now: datetime,
) -> None:
    replies = iter(replies)
    if session_id is not None:
        total_tokens = int(next(replies) or 0)
        if total_tokens >= token_budget:
            raise TokenBudgetReached(token_budget, total_tokens)
    if org_id is None:
        return
    limits = {_text(period): Decimal(_text(limit)) for period, limit in next(replies).items()}
    spent = dict(zip(SPEND_PERIODS, next(replies), strict=True))
    # Longest period first: its reset is the one that actually unblocks work.
    for period in reversed(SPEND_PERIODS):
        if period not in limits:
            continue
        spent_usd = counter_usd(spent[period])
        if spent_usd >= limits[period]:
            raise SpendLimitReached(
                period, limits[period], spent_usd, period_bounds(period, now)[1]
            )


def record(
    redis,
    *,
    org_id: int | None,
    usage: TokenUsage,
    source: SpendSource,
    session_id: int | None = None,
    now: datetime | None = None,
) -> None:
    """Add one LLM call's usage to the organisation's spend and the session's total.

    All writes go in one pipeline:

    - With ``org_id`` set and a cost above 0, the cost goes into the organisation's
      day, week, month and year counters and into the day's per-source hash, each
      with its period TTL.
    - With ``session_id`` set, every token count and the cost go into the session
      hash, ``successful_requests`` grows by 1 and the hash's TTL is refreshed. A
      zero-cost call still adds its tokens.

    Args:
        redis: A synchronous ``redis.Redis`` client.
        now: Picks the periods; defaults to the current UTC time.
    """
    try:
        with redis.pipeline(transaction=True) as pipeline:
            if _queue_record(
                pipeline, org_id=org_id, usage=usage, source=source, session_id=session_id, now=now
            ):
                pipeline.execute()
    except RedisError as error:
        logger.warning(
            "Spend ledger could not record usage: org={} session={} source={} error={}",
            org_id,
            session_id,
            source,
            error,
        )


def check(
    redis,
    *,
    org_id: int | None,
    session_id: int | None = None,
    token_budget: int | None = None,
    now: datetime | None = None,
) -> None:
    """Refuse an LLM call the session's token budget or the organisation's limits do not allow.

    Reads the session total, the limits hash and the four period counters in one round
    trip. A missing limits hash, or a period absent from it, means no limit.

    Args:
        redis: A synchronous ``redis.Redis`` client.
        org_id: ``None`` skips the spend limits.
        token_budget: Already resolved by the caller; ``None`` means no budget.
        now: Picks the periods; defaults to the current UTC time.

    Raises:
        TokenBudgetReached: The session's ``total_tokens`` is at or above ``token_budget``.
        SpendLimitReached: A period's spend is at or above its limit; names the longest
            such period.
    """
    if token_budget is None:
        # Without a budget the session total cannot refuse, so it is not read.
        session_id = None
    if org_id is None and session_id is None:
        return
    now = now or datetime.now(UTC)
    try:
        with redis.pipeline(transaction=False) as pipeline:
            _queue_check_reads(pipeline, org_id=org_id, session_id=session_id, now=now)
            replies = pipeline.execute()
    except RedisError as error:
        logger.warning(
            "Spend ledger could not check, allowing the call: org={} session={} error={}",
            org_id,
            session_id,
            error,
        )
        return
    _raise_if_refused(
        replies, org_id=org_id, session_id=session_id, token_budget=token_budget, now=now
    )


async def arecord(
    redis,
    *,
    org_id: int | None,
    usage: TokenUsage,
    source: SpendSource,
    session_id: int | None = None,
    now: datetime | None = None,
) -> None:
    """Async ``record`` for a ``redis.asyncio.Redis`` client."""
    try:
        async with redis.pipeline(transaction=True) as pipeline:
            if _queue_record(
                pipeline, org_id=org_id, usage=usage, source=source, session_id=session_id, now=now
            ):
                await pipeline.execute()
    except RedisError as error:
        logger.warning(
            "Spend ledger could not record usage: org={} session={} source={} error={}",
            org_id,
            session_id,
            source,
            error,
        )


async def acheck(
    redis,
    *,
    org_id: int | None,
    session_id: int | None = None,
    token_budget: int | None = None,
    now: datetime | None = None,
) -> None:
    """Async ``check`` for a ``redis.asyncio.Redis`` client.

    Raises:
        TokenBudgetReached: The session's ``total_tokens`` is at or above ``token_budget``.
        SpendLimitReached: A period's spend is at or above its limit; names the longest
            such period.
    """
    if token_budget is None:
        # Without a budget the session total cannot refuse, so it is not read.
        session_id = None
    if org_id is None and session_id is None:
        return
    now = now or datetime.now(UTC)
    try:
        async with redis.pipeline(transaction=False) as pipeline:
            _queue_check_reads(pipeline, org_id=org_id, session_id=session_id, now=now)
            replies = await pipeline.execute()
    except RedisError as error:
        logger.warning(
            "Spend ledger could not check, allowing the call: org={} session={} error={}",
            org_id,
            session_id,
            error,
        )
        return
    _raise_if_refused(
        replies, org_id=org_id, session_id=session_id, token_budget=token_budget, now=now
    )
