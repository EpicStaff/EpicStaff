"""LLM token usage of sessions: where a graph message carries it, and the running total.

The running total lives in a Redis hash per session (``session_token_usage_key``) that
the spend ledger adds every LLM call to. Reading it instead of re-reading the messages
gives a session's full total with one HGETALL, however long the run took.
"""

from collections.abc import Iterable

import redis
from src.shared.redis_keys import SESSION_TOKEN_USAGE_TTL_SECONDS, session_token_usage_key

TOKEN_COUNT_FIELDS = (
    "total_tokens",
    "prompt_tokens",
    "completion_tokens",
    "successful_requests",
    "cached_prompt_tokens",
    "cache_write_prompt_tokens",
)
COST_FIELD = "total_cost_usd"


def empty_token_usage() -> dict:
    return {**dict.fromkeys(TOKEN_COUNT_FIELDS, 0), COST_FIELD: 0.0}


def extract_token_usage(message_data: dict | None) -> dict | None:
    """Return the token usage a graph message carries, or None.

    Agent and task nodes put it under ``output.token_usage``; other messages may carry
    it at the top level of ``message_data``.
    """
    message_data = message_data or {}
    output = message_data.get("output")
    if isinstance(output, dict) and "token_usage" in output:
        return output["token_usage"] or None
    return message_data.get("token_usage") or None


def sum_token_usage(message_data_list: Iterable[dict | None]) -> dict:
    """Sum the token usage of graph messages; fields a message lacks count as zero."""
    total_usage = empty_token_usage()
    for message_data in message_data_list:
        token_usage = extract_token_usage(message_data)
        if not token_usage:
            continue
        for field in TOKEN_COUNT_FIELDS:
            total_usage[field] += int(token_usage.get(field) or 0)
        total_usage[COST_FIELD] += float(token_usage.get(COST_FIELD) or 0)
    return total_usage


class SessionTokenUsageCounter:
    """Reads the running token-usage totals the spend ledger keeps per session."""

    def __init__(self, redis_client: redis.Redis):
        self.redis_client = redis_client

    def seed_if_missing(self, session_id: int, token_usage: dict) -> None:
        """Restore a session's total from `token_usage` when its hash has expired.

        For a session resumed after a long pause: its total must count the tokens used
        before it. Only while crew does not run the session, so nothing adds in between.
        """
        total_key = session_token_usage_key(session_id)
        if self.redis_client.exists(total_key):
            return
        mapping = {field: int(token_usage.get(field) or 0) for field in TOKEN_COUNT_FIELDS}
        mapping[COST_FIELD] = float(token_usage.get(COST_FIELD) or 0)
        with self.redis_client.pipeline(transaction=True) as pipeline:
            pipeline.hset(total_key, mapping=mapping)
            pipeline.expire(total_key, SESSION_TOKEN_USAGE_TTL_SECONDS)
            pipeline.execute()

    def read(self, session_id: int) -> dict:
        """Return the session's total so far; zeros when nothing was added."""
        stored = self.redis_client.hgetall(session_token_usage_key(session_id))
        total_usage = empty_token_usage()
        for field in TOKEN_COUNT_FIELDS:
            total_usage[field] = int(stored.get(field, 0))
        total_usage[COST_FIELD] = float(stored.get(COST_FIELD, 0))
        return total_usage
