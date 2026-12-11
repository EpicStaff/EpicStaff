"""The `{code, detail}` crew shows for a failed run: the only place that words one.

Words what the loop recorded (``LoopFailure``) or what a runner raised. Every detail is
built from structured fields (agent and model names, the secret's config and field),
never from an exception's text, which can quote a provider's message or the prompt.
"""

from foundation.schemas import ErrorDetailSchema

from app.exceptions import LoopFailedError
from app.llm.failure_kinds import LlmFailureKind
from app.loop.result import LoopCallFailed, LoopFailure, LoopTimedOut

# What crew shows when a failure has no user-safe fact of its own.
AGENT_FAILED = ErrorDetailSchema(code="agent_failed", detail="The agent failed.")

# The kinds a provider's answer can name; `{model}` is the model as the user configured it.
_LLM_FAILURE_WORDING: dict[LlmFailureKind, tuple[str, str]] = {
    LlmFailureKind.CONTEXT_WINDOW: (
        "llm_context_window",
        'The prompt is too long for model "{model}".',
    ),
    LlmFailureKind.CONTENT_REFUSED: (
        "llm_content_refused",
        'The provider of model "{model}" refused the request because of its content policy.',
    ),
    LlmFailureKind.AUTH: (
        "llm_auth",
        'The provider rejected the API key for model "{model}".',
    ),
    LlmFailureKind.RATE_LIMIT: (
        "llm_rate_limit",
        'The provider\'s rate limit for model "{model}" was reached.',
    ),
    LlmFailureKind.MODEL_NOT_FOUND: (
        "llm_model_not_found",
        'The provider has no model "{model}".',
    ),
    LlmFailureKind.TIMEOUT: (
        "llm_timeout",
        'The provider of model "{model}" took too long to answer.',
    ),
    LlmFailureKind.UNAVAILABLE: (
        "llm_unavailable",
        'The provider of model "{model}" isn\'t responding.',
    ),
    LlmFailureKind.REQUEST_FAILED: (
        "llm_failed",
        'The LLM request for model "{model}" failed.',
    ),
}


def loop_failure_detail(failure: LoopFailure) -> ErrorDetailSchema:
    """Return the user-safe `{code, detail}` for why a loop run failed."""
    if isinstance(failure, LoopTimedOut):
        return ErrorDetailSchema(
            code="agent_timeout",
            detail=(
                f'Agent "{failure.agent_name}" didn\'t finish within '
                f"{failure.time_limit_s:g} seconds."
            ),
        )
    return _call_failure_detail(failure)


def run_error_detail(error: Exception) -> ErrorDetailSchema:
    """Return the user-safe `{code, detail}` for an exception that ended a run.

    Only a failed loop run has a fact of its own; any other error's text is internal, so
    it reads as the generic "The agent failed."
    """
    if isinstance(error, LoopFailedError):
        return loop_failure_detail(error.failure)
    return AGENT_FAILED


def _call_failure_detail(failure: LoopCallFailed) -> ErrorDetailSchema:
    if failure.kind is LlmFailureKind.UNKNOWN:
        return AGENT_FAILED
    if failure.secret is not None:
        return ErrorDetailSchema(
            code="llm_secret_unreadable",
            detail=(
                f'LLM config "{failure.secret.config_name}": '
                f"{failure.secret.field_name} could not be decrypted."
            ),
        )
    code, detail = _LLM_FAILURE_WORDING[failure.kind]
    return ErrorDetailSchema(code=code, detail=detail.format(model=failure.model_name))
