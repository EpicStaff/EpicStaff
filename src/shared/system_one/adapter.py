from typing import Any

from src.shared.models.sessions import TokenUsage
from src.shared.models.system_one import SystemOneConfigData, SystemOneQuestion, SystemOneResult
from src.shared.spend import SpendLimitReached, TokenBudgetReached
from src.shared.system_one.base import SystemOneAdapter, SystemOneError
from src.shared.system_one.constants import LLM_PROVIDER, OPENAI_PROVIDER, TYPESAFE_PROVIDER
from src.shared.system_one.llm_adapter import LlmSystemOneAdapter
from src.shared.system_one.openai_adapter import OpenAIDecisionsAdapter
from src.shared.system_one.typesafe_adapter import TypeSafeAdapter

SYSTEM_ONE_ADAPTERS: dict[str, SystemOneAdapter] = {
    TYPESAFE_PROVIDER: TypeSafeAdapter(),
    LLM_PROVIDER: LlmSystemOneAdapter(),
    OPENAI_PROVIDER: OpenAIDecisionsAdapter(),
}


def _check_answers(
    result: SystemOneResult, questions: dict[str, SystemOneQuestion]
) -> SystemOneResult:
    for name, question in questions.items():
        answer = result.answers.get(name)
        if answer is None:
            raise SystemOneError(f"No answer for question '{name}'.")
        if answer.type != question.type:
            raise SystemOneError(
                f"Answer for question '{name}' has type '{answer.type}', "
                f"expected '{question.type}'."
            )
        if answer.type == "choice" and answer.choice not in question.criteria:
            raise SystemOneError(
                f"Answer for question '{name}' chose an option that was not asked."
            )
    asked = {name: result.answers[name] for name in questions}
    return result.model_copy(update={"answers": asked})


async def evaluate(
    config: SystemOneConfigData,
    state: dict[str, Any],
    questions: dict[str, SystemOneQuestion],
    *,
    redis=None,
    org_id: int | None = None,
    session_id: int | None = None,
    token_budget: int | None = None,
) -> tuple[SystemOneResult, TokenUsage]:
    """Answer ``questions`` about ``state`` with the config's provider.

    With ``redis`` set, the provider call is checked against and recorded in the spend
    ledger (see ``SystemOneAdapter``).

    Raises:
        SystemOneError: The provider failed or returned an unusable answer.
        TokenBudgetReached: The session's token budget refuses the call.
        SpendLimitReached: The organisation's spend limit refuses the call.
    """
    adapter = SYSTEM_ONE_ADAPTERS.get(config.provider)
    if adapter is None:
        raise SystemOneError(f"No System One adapter for provider '{config.provider}'.")
    try:
        result, usage = await adapter.evaluate(
            config=config,
            state=state,
            questions=questions,
            redis=redis,
            org_id=org_id,
            session_id=session_id,
            token_budget=token_budget,
        )
    except (SystemOneError, SpendLimitReached, TokenBudgetReached):
        raise
    except Exception as error:
        raise SystemOneError(f"System One provider '{config.provider}' failed.") from error
    return _check_answers(result, questions), usage
