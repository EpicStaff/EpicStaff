"""Exceptions the spend ledger raises when a call must not run."""

from datetime import datetime
from decimal import Decimal

SPEND_LIMIT_REACHED_CODE = "spend_limit_reached"
"""The ``code`` of the 429 body that refuses work at a spend limit."""


class SpendLimitReached(Exception):  # noqa: N818
    """The organisation reached its spend limit for ``period``.

    ``check`` always fills every detail. Crew raises it without details when the agent
    service reports the stop only as ``StopReason.SPEND_LIMIT_REACHED``; the type alone
    decides the session stop.
    """

    def __init__(
        self,
        period: str | None = None,
        limit_usd: Decimal | None = None,
        spent_usd: Decimal | None = None,
        resets_at: datetime | None = None,
    ):
        self.period = period
        self.limit_usd = limit_usd
        self.spent_usd = spent_usd
        self.resets_at = resets_at
        super().__init__(period, limit_usd, spent_usd, resets_at)

    def __str__(self) -> str:
        # Shown to users as a failure reason (a RAG's `error_message`), so no figures.
        return "Spend limit reached"

    def response_body(self) -> dict[str, str]:
        """Return the JSON body of the 429 that refuses work at the limit.

        Only for an exception ``check`` raised: it needs every detail.
        """
        period_adjective = {"day": "daily", "week": "weekly", "month": "monthly", "year": "yearly"}
        limit_usd = f"{self.limit_usd:.2f}"
        return {
            "code": SPEND_LIMIT_REACHED_CODE,
            "period": self.period,
            "limit_usd": limit_usd,
            "spent_usd": str(self.spent_usd),
            "resets_at": self.resets_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "detail": (
                f"This organization reached its {period_adjective[self.period]} spend limit "
                f"(${limit_usd}). It resets on {self.resets_at:%Y-%m-%d %H:%M} UTC."
            ),
        }


def spend_refusal(response) -> SpendLimitReached | None:
    """Return the refusal an HTTP response carries, None for any other response.

    Args:
        response: An ``httpx.Response``; only a 429 with the body of
            ``SpendLimitReached.response_body`` is a refusal.
    """
    if response.status_code != 429:
        return None
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict) or body.get("code") != SPEND_LIMIT_REACHED_CODE:
        return None
    return SpendLimitReached(
        body["period"],
        Decimal(body["limit_usd"]),
        Decimal(body["spent_usd"]),
        datetime.fromisoformat(body["resets_at"]),
    )


class TokenBudgetReached(Exception):  # noqa: N818
    """The session used its per-run token budget."""

    def __init__(self, token_budget: int, total_tokens: int):
        self.token_budget = token_budget
        self.total_tokens = total_tokens
        super().__init__(token_budget, total_tokens)
