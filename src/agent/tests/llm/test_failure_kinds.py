"""The kind of a failed LLM call is read from the exception's class, never its text."""

import inspect

import httpx
import litellm
import pytest

from app.exceptions import FallbackLLMFailedError, SecretDecryptionError
from app.llm.failure_kinds import LlmFailureKind, classify_llm_failure


def provider_error(error_type: type[Exception], message: str = "provider said no") -> Exception:
    """Build a litellm error the way its provider adapters raise it."""
    kwargs: dict = {"message": message, "llm_provider": "openai", "model": "gpt-4o"}
    parameters = inspect.signature(error_type.__init__).parameters
    if "response" in parameters:
        kwargs["response"] = httpx.Response(500, request=httpx.Request("POST", "https://provider.test"))
    if "status_code" in parameters:
        kwargs["status_code"] = 500
    return error_type(**kwargs)


@pytest.mark.parametrize(
    ("error_type", "expected"),
    [
        (litellm.AuthenticationError, LlmFailureKind.AUTH),
        (litellm.RateLimitError, LlmFailureKind.RATE_LIMIT),
        (litellm.ContextWindowExceededError, LlmFailureKind.CONTEXT_WINDOW),
        (litellm.NotFoundError, LlmFailureKind.MODEL_NOT_FOUND),
        (litellm.ServiceUnavailableError, LlmFailureKind.UNAVAILABLE),
        (litellm.APIConnectionError, LlmFailureKind.UNAVAILABLE),
        (litellm.ContentPolicyViolationError, LlmFailureKind.CONTENT_REFUSED),
        (litellm.Timeout, LlmFailureKind.TIMEOUT),
        # Parents of the classes above, and classes with no kind of their own.
        (litellm.BadRequestError, LlmFailureKind.REQUEST_FAILED),
        (litellm.InternalServerError, LlmFailureKind.REQUEST_FAILED),
        (litellm.APIError, LlmFailureKind.REQUEST_FAILED),
    ],
    ids=lambda value: value.__name__ if isinstance(value, type) else str(value),
)
def test_each_litellm_error_has_its_kind(error_type, expected):
    assert classify_llm_failure(provider_error(error_type)) is expected


def test_a_litellm_error_with_no_openai_parent_is_a_failed_request():
    error = litellm.BudgetExceededError(current_cost=2.0, max_budget=1.0)

    assert classify_llm_failure(error) is LlmFailureKind.REQUEST_FAILED


@pytest.mark.parametrize(
    "error",
    [RuntimeError("socket closed"), ValueError("Expecting value: line 1 column 1"), TimeoutError()],
    ids=["runtime-error", "parse-error", "timeout-error"],
)
def test_an_error_from_outside_litellm_is_unknown(error):
    assert classify_llm_failure(error) is LlmFailureKind.UNKNOWN


def test_a_sealed_secret_that_didnt_open_is_its_own_kind():
    assert (
        classify_llm_failure(SecretDecryptionError("Main", "api_key"))
        is LlmFailureKind.SECRET_UNREADABLE
    )


@pytest.mark.parametrize(
    ("cause", "expected"),
    [
        (provider_error(litellm.AuthenticationError), LlmFailureKind.AUTH),
        (RuntimeError("bug"), LlmFailureKind.UNKNOWN),
    ],
    ids=["llm-cause", "non-llm-cause"],
)
def test_a_failed_fallback_is_classified_by_the_fallbacks_own_error(cause, expected):
    try:
        raise FallbackLLMFailedError("both LLMs failed") from cause
    except FallbackLLMFailedError as error:
        assert classify_llm_failure(error) is expected
