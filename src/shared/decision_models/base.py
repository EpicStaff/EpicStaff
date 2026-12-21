from typing import Any, Protocol

from src.shared.models.decision_models import DecisionConfigData, DecisionQuestion, DecisionResult
from src.shared.models.sessions import TokenUsage

LLM_PROVIDER = "llm"


class DecisionModelError(Exception):
    """Message is written by us and safe to show in session messages.

    Never carries provider response text or keys.
    """


class DecisionModelAdapter(Protocol):
    """Answers decision model questions through one provider.

    With ``redis`` set, the adapter checks the spend ledger before its paid call (raising
    ``TokenBudgetReached`` / ``SpendLimitReached`` unwrapped) and records the call's usage
    under ``SpendSource.CLASSIFICATION`` right after it.
    """

    async def evaluate(
        self,
        *,
        config: DecisionConfigData,
        state: dict[str, Any],
        questions: dict[str, DecisionQuestion],
        redis=None,
        org_id: int | None = None,
        session_id: int | None = None,
        token_budget: int | None = None,
    ) -> tuple[DecisionResult, TokenUsage]: ...
