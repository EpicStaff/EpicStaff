"""Handlers for the chat service's own errors, registered with foundation's registry.

Importing this module registers them. Litestar's refusals and request validation come
from foundation. `get_error_handlers` swaps in two of chat's own: Litestar's other 400s
(a body it cannot decode) keep chat's `validation_error` code, which the desk dialogs
branch on, and the 500 catch-all answers the same body as foundation's but keeps
database text out of the log. Every answer has the one shared error shape.
"""

from collections.abc import Callable

from common.logging import traceback_without_database_text
from domain.errors import ChatError, NullFieldsError
from foundation.schemas import INTERNAL_ERROR_DETAIL, UNKNOWN_ERROR_CODE, ErrorDetailSchema
from foundation.utils.litestar import error_handler
from litestar import Request, Response, status_codes
from litestar.exceptions import HTTPException, ValidationException
from loguru import logger

__all__ = [
    "body_validation_error",
    "get_error_handlers",
    "handle_chat_error",
    "handle_null_fields_error",
    "handle_recursion_error",
]


@error_handler.registry(ChatError)
def handle_chat_error(request: Request, error: ChatError) -> Response:
    """Answer a domain error with its own status, code and message.

    The `field` an error names becomes `attr`; its other extras (a cap's `max`, a
    `retry_after`, a close reason, contract errors) become `context`. A `retry_after` is also
    sent as the `Retry-After` header.
    """
    message = error.message
    if error.status_code >= 500:
        logger.error("{} {}: {}", request.method, request.url.path, error)
        # A server error's own text is for the log: it can name an internal endpoint or status
        # ("HTTP 500 from /api/auth/introspect/"). The caller gets the type's fixed message.
        message = error.default_message
    context = dict(error.extra)
    attr = context.pop("field", None)
    response = error_handler.create_response(
        status_code=error.status_code,
        errors=[
            ErrorDetailSchema(code=error.code, detail=message, attr=attr, context=context or None)
        ],
    )
    if "retry_after" in context:
        # Also as the standard header, which HTTP clients and bot libraries wait on by themselves.
        response.headers["Retry-After"] = str(context["retry_after"])
    return response


@error_handler.registry(NullFieldsError)
def handle_null_fields_error(request: Request, error: NullFieldsError) -> Response:
    """Answer one item per field the update set to null, each under its field."""
    return error_handler.create_response(
        status_code=error.status_code,
        errors=[
            ErrorDetailSchema(code=error.code, detail=error.message, attr=field)
            for field in error.fields
        ],
    )


@error_handler.registry(RecursionError)
def handle_recursion_error(request: Request, error: RecursionError) -> Response:
    # The JSON decoder recurses per nesting level, so a deeply nested body ends here, not in validation.
    return error_handler.create_response(
        status_code=status_codes.HTTP_400_BAD_REQUEST,
        errors=[
            ErrorDetailSchema(code="validation_error", detail="The body is nested too deeply.")
        ],
    )


def body_validation_error(request: Request, errors: list[dict]) -> ValidationException:
    """Litestar's own 400 for a body, with `errors` in its shape: clients read one shape for both.

    For a body rule the schema cannot check, such as a byte limit the deployment sets.
    """
    return ValidationException(
        detail=f"Validation failed for {request.method} {request.url.path}", extra=errors
    )


def handle_http_exception(request: Request, error: HTTPException) -> Response:
    """Answer Litestar's own 400s with chat's `validation_error` code; others as foundation does.

    A body Litestar cannot decode (an unpaired surrogate escape, malformed JSON) raises a
    plain 400, not a `ValidationException`, so foundation would answer it `bad_request`.
    """
    if error.status_code != status_codes.HTTP_400_BAD_REQUEST:
        return error_handler.foundation_handle_http_exception(request, error)
    return error_handler.create_response(
        status_code=error.status_code,
        errors=[ErrorDetailSchema(code="validation_error", detail=error.detail)],
    )


def handle_unexpected(request: Request, error: Exception) -> Response:
    """Answer any error no other handler claims with foundation's fixed 500.

    Replaces foundation's catch-all only to log differently: not `logger.exception`,
    which prints a database error's message, and that quotes the failing row.
    """
    logger.error(
        "Unhandled error on {} {}\n{}",
        request.method,
        request.url.path,
        traceback_without_database_text(error),
    )
    return error_handler.create_response(
        status_code=status_codes.HTTP_500_INTERNAL_SERVER_ERROR,
        errors=[ErrorDetailSchema(code=UNKNOWN_ERROR_CODE, detail=INTERNAL_ERROR_DETAIL)],
    )


def get_error_handlers() -> dict[type[Exception], Callable[[Request, Exception], Response]]:
    """Return foundation's registered handlers with chat's two replacements in place."""
    return {
        **error_handler.get_handlers(),
        HTTPException: handle_http_exception,
        Exception: handle_unexpected,
    }
