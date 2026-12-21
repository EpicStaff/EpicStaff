import re
from typing import Any

import litellm
from litellm.llms.base_llm.chat.transformation import BaseLLMException
from litellm.types.decisions import DecisionsResponse
from pydantic import ValidationError
from src.shared.decision_models.base import DecisionModelError
from src.shared.litellm_environment_references import reject_environment_references
from src.shared.litellm_model_names import litellm_lookup_name
from src.shared.models.decision_models import DecisionConfigData, DecisionQuestion, DecisionResult
from src.shared.models.sessions import TokenUsage
from src.shared.spend import SpendSource, acheck, arecord

PROVIDER_TIMEOUT_SECONDS = 30.0
_PLAIN_MODEL_NAME = re.compile(r"[A-Za-z0-9._\-/:@]{1,128}")


def _connection_arguments(config: DecisionConfigData) -> dict[str, str]:
    """Return the connection arguments and the key for the litellm call. Holds the key: never log it."""
    arguments = {name: value for name, value in config.connection.items() if value}
    api_key = (config.api_key or "").strip()
    if api_key:
        arguments["api_key"] = api_key
    reject_environment_references(arguments)
    return arguments


def _question_body(question: DecisionQuestion, provider: str) -> dict[str, Any]:
    body = question.model_dump(mode="json", exclude_none=True)
    # TypeSafe gets blank texts as they are: existing flows already send them that way.
    if provider == "typesafe" or question.type == "score":
        return body
    criteria = {
        name: text if text.strip() else None for name, text in body.pop("criteria", {}).items()
    }
    if question.type == "noul":
        criteria = {name: text for name, text in criteria.items() if text}
    return {**body, "criteria": criteria} if criteria else body


def _failure(error: Exception) -> DecisionModelError:
    """Word a failed litellm call without any of its text, which quotes the provider's reply."""
    # litellm raises its own HTTP 400 and 401 errors before it sends anything, so the status alone
    # does not mean that the provider answered. A real reply leaves a BaseLLMException in the
    # context (not always in the cause); a synthesized status means that there was no reply.
    original = error.__context__
    if isinstance(original, BaseLLMException) and not original.status_code_is_synthesized:
        return _failure_for_status(original.status_code)
    if isinstance(error, litellm.Timeout):
        return DecisionModelError("The provider did not answer in time.")
    if isinstance(error, litellm.APIConnectionError):
        return DecisionModelError("The provider is unreachable or its answer could not be read.")
    return DecisionModelError("The provider call failed.")


def _failure_for_status(status_code: int) -> DecisionModelError:
    if status_code in (400, 422):
        return DecisionModelError(f"The provider refused the request (HTTP {status_code}).")
    if status_code in (401, 403):
        return DecisionModelError("The provider rejected the API key.")
    if status_code in (408, 504):
        return DecisionModelError("The provider did not answer in time.")
    if status_code == 429:
        return DecisionModelError("The provider's rate limit was reached.")
    if status_code >= 500:
        return DecisionModelError("The provider failed or returned a malformed answer.")
    return DecisionModelError(f"The provider returned HTTP {status_code}.")


def _token_usage(response: DecisionsResponse) -> TokenUsage:
    # The provider writes these numbers and litellm does not check their sign: a negative one
    # would lower the session's recorded total.
    reported = response.usage
    prompt_tokens = max(0, reported.input_tokens) if reported else 0
    completion_tokens = max(0, reported.output_tokens) if reported else 0
    return TokenUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
        successful_requests=1,
        cached_prompt_tokens=max(0, reported.cached_tokens) if reported else 0,
        cache_write_prompt_tokens=max(0, reported.cache_write_tokens) if reported else 0,
        total_cost_usd=max(0.0, response.hidden_params.get("response_cost") or 0.0),
    )


class LiteLLMDecisionModelAdapter:
    """One `litellm.asystemone` call per entry, for every provider of the model catalog; no retry.

    Errors are raised outside any `except` block so that no litellm, httpx or pydantic
    exception (whose text can quote the key or the provider's reply) stays attached.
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
    ) -> tuple[DecisionResult, TokenUsage]:
        if redis is not None:
            await acheck(redis, org_id=org_id, session_id=session_id, token_budget=token_budget)
        failure: DecisionModelError | None = None
        try:
            response = await litellm.asystemone(
                model=litellm_lookup_name(config.provider, config.model_name),
                state=state,
                questions={
                    name: _question_body(question, config.provider)
                    for name, question in questions.items()
                },
                timeout=PROVIDER_TIMEOUT_SECONDS,
                max_retries=0,
                **_connection_arguments(config),
            )
        except Exception as error:
            failure = _failure(error)
        if failure:
            raise failure

        usage = _token_usage(response)
        # Recorded before the answers are checked: an unusable answer is still billed.
        if redis is not None:
            await arecord(
                redis,
                org_id=org_id,
                usage=usage,
                source=SpendSource.CLASSIFICATION,
                session_id=session_id,
            )

        reported_model = response.model or ""
        try:
            result = DecisionResult(
                answers={name: answer.model_dump() for name, answer in response.answers.items()},
                provider=config.provider,
                model_version=(
                    reported_model
                    if _PLAIN_MODEL_NAME.fullmatch(reported_model)
                    else config.model_name
                ),
            )
        except ValidationError:
            failure = DecisionModelError("The provider failed or returned a malformed answer.")
        if failure:
            raise failure
        return result, usage
