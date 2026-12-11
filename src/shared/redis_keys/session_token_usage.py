SESSION_TOKEN_USAGE_TTL_SECONDS = 24 * 60 * 60
"""Refreshed on every addition, so it counts from the session's last LLM call."""


def session_token_usage_key(session_id: int) -> str:
    """Name of the Redis hash summing one session's LLM token usage.

    The spend ledger (``shared.spend``) adds every LLM call's usage, and django_app reads
    the hash when it stores the session's status, so the total covers the whole run
    however long it took. Fields: the integer token counters, ``successful_requests``
    and ``total_cost_usd``.
    """
    return f"session:{session_id}:token_usage"
