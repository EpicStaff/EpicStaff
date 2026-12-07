"""The LiteLLM errors that switch an LLM call to its fallback config.

Lives in crew's suite, like the other `src.shared` tests here, because the shared
package has no test target of its own.
"""

import litellm
import pytest

from src.shared.llm_fallback_triggers import FALLBACK_TRIGGERS, _resolve_present_exception_classes


def test_missing_fallback_trigger_class_is_skipped_not_widened_to_api_error(monkeypatch):
    monkeypatch.delattr(litellm, "BadGatewayError")

    resolved = _resolve_present_exception_classes(("RateLimitError", "BadGatewayError"))

    assert resolved == (litellm.RateLimitError,)


@pytest.mark.parametrize(
    "error_name",
    [
        "RateLimitError",
        "APIConnectionError",
        "Timeout",
        "InternalServerError",
        "ServiceUnavailableError",
        "BadGatewayError",
        "AuthenticationError",
        "PermissionDeniedError",
        "NotFoundError",
    ],
)
def test_provider_errors_trigger_the_fallback(error_name):
    assert issubclass(getattr(litellm, error_name), FALLBACK_TRIGGERS)


def test_request_errors_do_not_trigger_the_fallback():
    for request_error in (
        litellm.BadRequestError,
        litellm.ContextWindowExceededError,
        litellm.ContentPolicyViolationError,
    ):
        assert not issubclass(request_error, FALLBACK_TRIGGERS)
