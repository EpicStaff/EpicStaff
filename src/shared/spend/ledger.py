"""Live spend ledger in Redis: ``check`` before an LLM call, ``record`` after it.

Every service that makes LLM calls for a session goes through this module, so the
session's running total in ``session:{id}:token_usage`` grows after every call, while
the work is still running. The ledger never breaks the call around it: a Redis error
is logged, ``record`` drops the usage and ``check`` allows the call.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from loguru import logger
from redis.exceptions import RedisError

from ..redis_keys.session_token_usage import (
    SESSION_TOKEN_USAGE_TTL_SECONDS,
    session_token_usage_key,
)
from .errors import TokenBudgetReached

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


class SpendSource(StrEnum):
    AGENT = "agent"
    CLASSIFICATION = "classification"
    KNOWLEDGE_INDEXING = "knowledge_indexing"
    KNOWLEDGE_SEARCH = "knowledge_search"
    FLOW_ASSISTANT = "flow_assistant"
    REALTIME = "realtime"


def _queue_session_usage(pipeline, session_id: int, usage: TokenUsage) -> None:
    key = session_token_usage_key(session_id)
    for field in _SESSION_TOKEN_FIELDS:
        pipeline.hincrby(key, field, getattr(usage, field))
    pipeline.hincrbyfloat(key, _SESSION_COST_FIELD, usage.total_cost_usd)
    pipeline.hincrby(key, _SESSION_REQUESTS_FIELD, 1)
    pipeline.expire(key, SESSION_TOKEN_USAGE_TTL_SECONDS)


def _raise_if_over_budget(total_tokens: str | None, token_budget: int) -> None:
    spent = int(total_tokens or 0)
    if spent >= token_budget:
        raise TokenBudgetReached(token_budget, spent)


def record(
    redis,
    *,
    org_id: int,
    usage: TokenUsage,
    source: SpendSource,
    session_id: int | None = None,
    now: datetime | None = None,
) -> None:
    """Add one LLM call's usage to the session's running total.

    With ``session_id`` set, every token count and the cost go into the session hash,
    ``successful_requests`` grows by 1 and the hash's TTL is refreshed. A zero-cost
    call still adds its tokens. ``org_id``, ``source`` and ``now`` are taken for the
    organisation's spend counters, which are not written yet.

    Args:
        redis: A synchronous ``redis.Redis`` client.
    """
    if session_id is None:
        return
    try:
        with redis.pipeline(transaction=True) as pipeline:
            _queue_session_usage(pipeline, session_id, usage)
            pipeline.execute()
    except RedisError as error:
        logger.warning(
            "Spend ledger could not record usage: session={} source={} error={}",
            session_id,
            source,
            error,
        )


def check(
    redis,
    *,
    org_id: int,
    session_id: int | None = None,
    token_budget: int | None = None,
    now: datetime | None = None,
) -> None:
    """Refuse an LLM call the session's per-run token budget does not allow.

    Args:
        redis: A synchronous ``redis.Redis`` client.
        token_budget: Already resolved by the caller; ``None`` means no budget.

    Raises:
        TokenBudgetReached: The session's ``total_tokens`` is at or above ``token_budget``.
    """
    if session_id is None or token_budget is None:
        return
    try:
        total_tokens = redis.hget(session_token_usage_key(session_id), "total_tokens")
    except RedisError as error:
        logger.warning(
            "Spend ledger could not check the token budget, allowing the call: session={} error={}",
            session_id,
            error,
        )
        return
    _raise_if_over_budget(total_tokens, token_budget)


async def arecord(
    redis,
    *,
    org_id: int,
    usage: TokenUsage,
    source: SpendSource,
    session_id: int | None = None,
    now: datetime | None = None,
) -> None:
    """Async ``record`` for a ``redis.asyncio.Redis`` client."""
    if session_id is None:
        return
    try:
        async with redis.pipeline(transaction=True) as pipeline:
            _queue_session_usage(pipeline, session_id, usage)
            await pipeline.execute()
    except RedisError as error:
        logger.warning(
            "Spend ledger could not record usage: session={} source={} error={}",
            session_id,
            source,
            error,
        )


async def acheck(
    redis,
    *,
    org_id: int,
    session_id: int | None = None,
    token_budget: int | None = None,
    now: datetime | None = None,
) -> None:
    """Async ``check`` for a ``redis.asyncio.Redis`` client.

    Raises:
        TokenBudgetReached: The session's ``total_tokens`` is at or above ``token_budget``.
    """
    if session_id is None or token_budget is None:
        return
    try:
        total_tokens = await redis.hget(session_token_usage_key(session_id), "total_tokens")
    except RedisError as error:
        logger.warning(
            "Spend ledger could not check the token budget, allowing the call: session={} error={}",
            session_id,
            error,
        )
        return
    _raise_if_over_budget(total_tokens, token_budget)
