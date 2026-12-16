"""What kind of failure ended an LLM call, read from the exception the call raised.

Only classifies: the user's wording for each kind lives in ``app.emitters.failure_details``.
The exception's own text is never read; it can quote the API key, the endpoint or the
prompt.
"""

from enum import StrEnum

import litellm

from app.exceptions import FallbackLLMFailedError, SecretDecryptionError
from shared.litellm_environment_references import EnvironmentReferenceError


class LlmFailureKind(StrEnum):
    CONTEXT_WINDOW = "context_window"
    CONTENT_REFUSED = "content_refused"
    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    MODEL_NOT_FOUND = "model_not_found"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    # A litellm or openai error with no kind of its own.
    REQUEST_FAILED = "request_failed"
    # A sealed secret of the LLM config didn't open, so no call was made.
    SECRET_UNREADABLE = "secret_unreadable"
    # A setting of the LLM config is a litellm environment reference (`os.environ/`,
    # `oidc/`), so no call was made.
    ENVIRONMENT_REFERENCE = "environment_reference"
    # Not an LLM error at all (a bug, a parse failure, a timeout of our own).
    UNKNOWN = "unknown"


# Checked in this order, so a subclass must come before its parent:
# ContextWindowExceededError and ContentPolicyViolationError subclass BadRequestError.
# An out-of-credit answer arrives as RateLimitError; litellm has no class of its own for it.
_RULES: tuple[tuple[tuple[str, ...], LlmFailureKind], ...] = (
    (("ContextWindowExceededError",), LlmFailureKind.CONTEXT_WINDOW),
    (("ContentPolicyViolationError",), LlmFailureKind.CONTENT_REFUSED),
    (("AuthenticationError",), LlmFailureKind.AUTH),
    (("RateLimitError",), LlmFailureKind.RATE_LIMIT),
    (("NotFoundError",), LlmFailureKind.MODEL_NOT_FOUND),
    (("Timeout",), LlmFailureKind.TIMEOUT),
    (("ServiceUnavailableError", "APIConnectionError"), LlmFailureKind.UNAVAILABLE),
)


def _resolve(names: tuple[str, ...]) -> tuple[type[BaseException], ...]:
    # A class missing from the installed litellm is skipped, so its errors read as the
    # generic request failure instead of breaking the import.
    return tuple(cls for name in names if (cls := getattr(litellm, name, None)) is not None)


_RESOLVED_RULES = tuple((_resolve(names), kind) for names, kind in _RULES)


def _is_llm_error(error: BaseException) -> bool:
    # litellm's errors subclass openai's, except a few of its own (budget, guardrail).
    return any(
        cls.__module__.partition(".")[0] in ("litellm", "openai") for cls in type(error).__mro__
    )


def failure_cause(error: BaseException) -> BaseException:
    """Return the error that ended the call: a fallback LLM's failure is its cause."""
    if isinstance(error, FallbackLLMFailedError) and error.__cause__ is not None:
        return error.__cause__
    return error


def classify_llm_failure(error: BaseException) -> LlmFailureKind:
    """Return the kind of failure `error` is; a fallback LLM's failure is read from its cause."""
    if isinstance(error, SecretDecryptionError):
        return LlmFailureKind.SECRET_UNREADABLE
    error = failure_cause(error)
    if isinstance(error, EnvironmentReferenceError):
        return LlmFailureKind.ENVIRONMENT_REFERENCE
    if not _is_llm_error(error):
        return LlmFailureKind.UNKNOWN
    for classes, kind in _RESOLVED_RULES:
        if classes and isinstance(error, classes):
            return kind
    return LlmFailureKind.REQUEST_FAILED
