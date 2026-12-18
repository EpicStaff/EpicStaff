from typing import Any, Protocol

from src.shared.models.sessions import TokenUsage
from src.shared.models.system_one import SystemOneConfigData, SystemOneQuestion, SystemOneResult

LLM_PROVIDER = "llm"


class SystemOneError(Exception):
    """Message is written by us and safe to show in session messages.

    Never carries provider response text or keys.
    """


class SystemOneAdapter(Protocol):
    """Answers System One questions through one provider.

    With ``redis`` set, the adapter checks the spend ledger before its paid call (raising
    ``TokenBudgetReached`` / ``SpendLimitReached`` unwrapped) and records the call's usage
    under ``SpendSource.CLASSIFICATION`` right after it.
    """

    async def evaluate(
        self,
        *,
        config: SystemOneConfigData,
        state: dict[str, Any],
        questions: dict[str, SystemOneQuestion],
        redis=None,
        org_id: int | None = None,
        session_id: int | None = None,
        token_budget: int | None = None,
    ) -> tuple[SystemOneResult, TokenUsage]: ...
