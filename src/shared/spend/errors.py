"""Exceptions the spend ledger raises when a call must not run."""

from datetime import datetime
from decimal import Decimal

from foundation.schemas import ErrorDetailSchema, ErrorResponseSchema
from pydantic import ValidationError

SPEND_LIMIT_REACHED_CODE = "spend_limit_reached"
"""The ``code`` of the error item in the 429 that refuses work at a spend limit."""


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

    def error_detail(self) -> ErrorDetailSchema:
        """Return the error item a 429 refusing work at the limit carries.

        ``detail`` names the period and the reset, safe to show a user; ``context`` holds
        the figures ``spend_refusal`` rebuilds the exception from. Only for an exception
        ``check`` raised: it needs every detail.
        """
        period_adjective = {"day": "daily", "week": "weekly", "month": "monthly", "year": "yearly"}
        limit_usd = f"{self.limit_usd:.2f}"
        return ErrorDetailSchema(
            code=SPEND_LIMIT_REACHED_CODE,
            detail=(
                f"This organization reached its {period_adjective[self.period]} spend limit "
                f"(${limit_usd}). It resets on {self.resets_at:%Y-%m-%d %H:%M} UTC."
            ),
            context={
                "period": self.period,
                "limit_usd": limit_usd,
                "spent_usd": f"{self.spent_usd:.6f}",
                "resets_at": self.resets_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        )


def spend_refusal(response) -> SpendLimitReached | None:
    """Return the refusal an HTTP response carries, None for any other response.

    Args:
        response: An ``httpx.Response``; only a 429 whose error envelope holds an item
            coded ``spend_limit_reached`` (``SpendLimitReached.error_detail``) is a refusal.
    """
    if response.status_code != 429:
        return None
    try:
        envelope = ErrorResponseSchema.model_validate_json(response.content)
    except ValidationError:
        return None
    for item in envelope.errors:
        if item.code == SPEND_LIMIT_REACHED_CODE and item.context is not None:
            context = item.context
            return SpendLimitReached(
                context["period"],
                Decimal(context["limit_usd"]),
                Decimal(context["spent_usd"]),
                datetime.fromisoformat(context["resets_at"]),
            )
    return None


class TokenBudgetReached(Exception):  # noqa: N818
    """The session used its per-run token budget."""

    def __init__(self, token_budget: int, total_tokens: int):
        self.token_budget = token_budget
        self.total_tokens = total_tokens
        super().__init__(token_budget, total_tokens)

    def __str__(self) -> str:
        # Shown to users as a failure reason, so no figures: they are on the attributes.
        return "Token budget reached"
