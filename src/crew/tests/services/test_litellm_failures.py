"""How a failed litellm call reads to the user: one stable code and fact per failure."""

import inspect

import httpx
import litellm
import pytest
from foundation.schemas import ErrorDetailSchema

from services.litellm_failures import describe_litellm_failure


def provider_error(error_type: type[Exception], message: str = "provider said no") -> Exception:
    """Build a litellm error the way its provider adapters raise it."""
    kwargs: dict = {"message": message, "llm_provider": "openai", "model": "gpt-4o"}
    parameters = inspect.signature(error_type.__init__).parameters
    if "response" in parameters:
        kwargs["response"] = httpx.Response(
            500, request=httpx.Request("POST", "https://provider.test")
        )
    if "status_code" in parameters:
        kwargs["status_code"] = 500
    return error_type(**kwargs)


@pytest.mark.parametrize(
    ("error_type", "expected"),
    [
        # Subclasses of BadRequestError: their rows must win over the generic failure.
        (
            litellm.ContextWindowExceededError,
            ErrorDetailSchema(
                code="llm_context_window", detail='The prompt is too long for model "gpt-4o".'
            ),
        ),
        (
            litellm.ContentPolicyViolationError,
            ErrorDetailSchema(
                code="llm_content_refused",
                detail='The provider of model "gpt-4o" refused the request because of its content policy.',
            ),
        ),
        # The second class of a two-class row.
        (
            litellm.APIConnectionError,
            ErrorDetailSchema(
                code="llm_unavailable", detail='The provider of model "gpt-4o" isn\'t responding.'
            ),
        ),
        # A class the table has no row for.
        (
            litellm.BadRequestError,
            ErrorDetailSchema(
                code="llm_failed", detail='The LLM request for model "gpt-4o" failed.'
            ),
        ),
    ],
    ids=lambda value: value.__name__ if isinstance(value, type) else None,
)
def test_each_litellm_error_maps_to_its_code_and_fact(error_type, expected):
    assert describe_litellm_failure(provider_error(error_type), "gpt-4o") == expected


@pytest.mark.parametrize(
    "error",
    [RuntimeError("socket closed"), ValueError("Expecting value: line 1 column 1"), TimeoutError()],
    ids=["runtime-error", "parse-error", "timeout-error"],
)
def test_an_error_from_outside_litellm_is_not_described(error):
    assert describe_litellm_failure(error, "gpt-4o") is None


def test_a_litellm_error_with_no_openai_parent_is_a_failed_request():
    error = litellm.BudgetExceededError(current_cost=2.0, max_budget=1.0)

    assert describe_litellm_failure(error, "gpt-4o") == ErrorDetailSchema(
        code="llm_failed", detail='The LLM request for model "gpt-4o" failed.'
    )

