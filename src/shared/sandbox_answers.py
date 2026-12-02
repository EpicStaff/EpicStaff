"""Reading what the sandbox answers a producer: a refused request, and a result's failure.

Shared by every producer's sandbox client, so each one shows a user only what the
sandbox meant for them: a `client_error` refusal's `detail`, a result's `{code, detail}`.
Anything else is logged and replaced with a fixed fact.
"""

from collections.abc import Mapping
from typing import Any

import httpx
from foundation.schemas import ErrorDetailSchema, ErrorResponseSchema, ErrorType
from loguru import logger
from pydantic import ValidationError

from .sandbox_errors import SANDBOX_SERVER_ERROR_MESSAGE, SandboxError

__all__ = ["log_unshown_answer", "refusal_error", "sandbox_failure", "stderr_with_failure"]


def refusal_error(response: httpx.Response) -> SandboxError:
    """Return the error for a non-2xx answer, showing its `detail` only when it is the caller's.

    A 5xx `detail` can be the raw text of an unhandled exception (foundation's fallback
    handler), and a proxy answers with its own HTML page, so only a 4xx carrying a
    `client_error` envelope is trusted to hold a fact meant for the user. Any other body
    is logged, never shown.
    """
    if response.status_code < 500:
        try:
            envelope = ErrorResponseSchema.model_validate_json(response.content)
        except ValidationError:
            envelope = None
        if envelope is not None and envelope.type is ErrorType.CLIENT_ERROR and envelope.errors:
            refusal = envelope.errors[0]
            return SandboxError(refusal.detail, code=refusal.code)
    log_unshown_answer(response)
    return SandboxError(SANDBOX_SERVER_ERROR_MESSAGE)


def log_unshown_answer(response: httpx.Response) -> None:
    """Log an answer whose body is not shown to the user."""
    logger.warning(
        "Sandbox answered {} {} with {}: {}",
        response.request.method,
        response.request.url.path,
        response.status_code,
        response.text,
    )


def sandbox_failure(code_result: Mapping[str, Any]) -> ErrorDetailSchema | None:
    """Return the sandbox platform failure a code result carries, or None if the code ran.

    A platform failure is the result's `error`, set by the sandbox, never by the user's
    code. An `error` that isn't a valid `{code, detail}` is logged and replaced with the
    generic server failure, so its content never reaches the user.
    """
    error = code_result.get("error")
    if error is None:
        return None
    try:
        return ErrorDetailSchema.model_validate(error)
    except ValidationError:
        logger.warning(
            "Code result {} has an error without code and detail",
            code_result.get("execution_id"),
        )
        return ErrorDetailSchema(code=SandboxError.code, detail=SANDBOX_SERVER_ERROR_MESSAGE)


def stderr_with_failure(stderr: str, failure: ErrorDetailSchema) -> str:
    """Return the code's own stderr, then the platform failure's `detail` on the line after it."""
    return f"{stderr}\n{failure.detail}" if stderr else failure.detail
