"""Exceptions the spend ledger raises when a call must not run."""

from datetime import datetime
from decimal import Decimal


class SpendLimitReached(Exception):  # noqa: N818
    """The organisation reached its spend limit for ``period``."""

    def __init__(self, period: str, limit_usd: Decimal, spent_usd: Decimal, resets_at: datetime):
        self.period = period
        self.limit_usd = limit_usd
        self.spent_usd = spent_usd
        self.resets_at = resets_at
        super().__init__(period, limit_usd, spent_usd, resets_at)


class TokenBudgetReached(Exception):  # noqa: N818
    """The session used its per-run token budget."""

    def __init__(self, token_budget: int, total_tokens: int):
        self.token_budget = token_budget
        self.total_tokens = total_tokens
        super().__init__(token_budget, total_tokens)
