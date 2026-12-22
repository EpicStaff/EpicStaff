from typing import Any

from src.shared.decision_models.base import LLM_PROVIDER, DecisionModelAdapter, DecisionModelError
from src.shared.decision_models.litellm_adapter import LiteLLMDecisionModelAdapter
from src.shared.decision_models.llm_adapter import LlmDecisionModelAdapter
from src.shared.models.decision_models import DecisionConfigData, DecisionQuestion, DecisionResult
from src.shared.models.sessions import TokenUsage
from src.shared.spend import SpendLimitReached, TokenBudgetReached

# Providers with their own adapter; every other one is called through litellm.
DECISION_MODEL_ADAPTERS: dict[str, DecisionModelAdapter] = {LLM_PROVIDER: LlmDecisionModelAdapter()}
_LITELLM_ADAPTER = LiteLLMDecisionModelAdapter()


def _check_answers(
    result: DecisionResult, questions: dict[str, DecisionQuestion]
) -> DecisionResult:
    for name, question in questions.items():
        answer = result.answers.get(name)
        if answer is None or answer.type != question.type:
            raise DecisionModelError(f"No answer for question '{name}'.")
        if answer.type == "choice" and answer.choice not in question.criteria:
            raise DecisionModelError(
                f"Answer for question '{name}' chose an option that was not asked."
            )
    asked = {name: result.answers[name] for name in questions}
    return result.model_copy(update={"answers": asked})


async def evaluate(
    config: DecisionConfigData,
    state: dict[str, Any],
    questions: dict[str, DecisionQuestion],
    *,
    redis=None,
    org_id: int | None = None,
    session_id: int | None = None,
    token_budget: int | None = None,
) -> tuple[DecisionResult, TokenUsage]:
    """Answer ``questions`` about ``state`` with the config's provider.

    With ``redis`` set, the provider call is checked against and recorded in the spend
    ledger (see ``DecisionModelAdapter``).

    Raises:
        DecisionModelError: The provider failed or returned an unusable answer.
        TokenBudgetReached: The session's token budget refuses the call.
        SpendLimitReached: The organisation's spend limit refuses the call.
    """
    adapter = DECISION_MODEL_ADAPTERS.get(config.provider, _LITELLM_ADAPTER)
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
    except (DecisionModelError, SpendLimitReached, TokenBudgetReached):
        raise
    except Exception as error:
        raise DecisionModelError(f"Decision model provider '{config.provider}' failed.") from error
    return _check_answers(result, questions), usage
