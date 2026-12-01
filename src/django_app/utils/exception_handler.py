import json
from http import HTTPStatus

from django.core.exceptions import PermissionDenied
from django.db import OperationalError
from django.http import Http404, JsonResponse
from django.utils.log import log_response
from django_app.settings import DEBUG
from foundation.transport.http.errors import (
    ClientConnectionError,
    ClientError,
    ClientNotFoundError,
    ClientRateLimitError,
    ClientValidationError,
)
from psycopg_pool import PoolTimeout
from rest_framework import status
from rest_framework.exceptions import APIException, NotFound, Throttled, ValidationError
from rest_framework.exceptions import PermissionDenied as DRFPermissionDenied
from rest_framework.settings import api_settings
from rest_framework.views import exception_handler
from tables.clients.errors import ClientError as OutboundClientError

from utils.exceptions import DatabasePoolExhaustedError
from utils.logger import logger

# Keys DRF generates itself; naming them back at the client adds no information.
_UNLABELLED_KEYS = frozenset({api_settings.NON_FIELD_ERRORS_KEY, "detail"})


def flatten_error_detail(detail) -> str:
    """Render DRF's nested error detail as plain text, one message per error."""
    if isinstance(detail, dict):
        return "; ".join(
            flatten_error_detail(value)
            if key in _UNLABELLED_KEYS
            else f"{key}: {flatten_error_detail(value)}"
            for key, value in detail.items()
        )

    if isinstance(detail, (list, tuple)):
        return "; ".join(flatten_error_detail(item) for item in detail)

    return str(detail)


def _upstream_detail(exc: ClientError) -> str | None:
    """Return what the upstream said, or the exception text when there is no body.

    `ClientTimeoutError` is raised without a response, and a response body can be empty,
    so neither is assumed to be there. `None` lets DRF fall back to its default detail
    rather than render an empty message.
    """
    response = getattr(exc, "response", None)
    if response is not None and response.text:
        return _upstream_message(response.text)
    return str(exc) or None


def _upstream_message(text: str) -> str:
    """The upstream failure in words, taken out of the envelope it arrived in.

    Services answer with the shared `{"type", "errors": [{"code", "detail", "attr"}]}`
    shape; handed on as it stands, that JSON is what the user reads on their screen.
    A body in any other shape is passed through, there being nothing to unwrap.
    """
    try:
        body = json.loads(text)
    except ValueError:
        return text

    if not isinstance(body, dict):
        return text

    errors = body.get("errors")
    if isinstance(errors, list):
        details = [
            error["detail"]
            for error in errors
            if isinstance(error, dict) and isinstance(error.get("detail"), str)
        ]
        if details:
            return "; ".join(details)

    detail = body.get("detail")
    return detail if isinstance(detail, str) and detail else text


def client_error_as_api_exception(exc: ClientError) -> APIException:
    """Translate a transport error from a proxied microservice into a DRF exception.

    An upstream 4xx is the caller's own request coming back refused, so it keeps its
    status: a conflict stays a conflict rather than becoming a gateway failure the
    caller can do nothing about. A dependency that could not be reached at all is
    service unavailable, which tells the caller the request is worth retrying. What is
    left - a timeout, an upstream 5xx, a response with no status at all - is this
    gateway's dependency failing, and is reported as a bad gateway.

    Only a 4xx hands on the upstream's words: they describe what was wrong with the
    caller's request. A bad gateway's body describes the upstream service itself, so
    the caller gets a fixed message and the body goes to the server log.
    """
    detail = _upstream_detail(exc)

    if isinstance(exc, ClientNotFoundError):
        return NotFound(detail)
    if isinstance(exc, ClientValidationError):
        return ValidationError(detail)
    if isinstance(exc, ClientRateLimitError):
        return Throttled(detail=detail)
    if isinstance(exc, ClientConnectionError):
        unreachable_error = APIException(detail)
        unreachable_error.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        unreachable_error.default_code = "upstream_service_unreachable"
        return unreachable_error

    status_code = getattr(getattr(exc, "response", None), "status_code", None)
    if status_code is not None and status.is_client_error(status_code):
        client_error = APIException(detail)
        client_error.status_code = status_code
        client_error.default_code = _status_code_name(status_code)
        return client_error

    logger.warning(
        "Proxied service call failed: {error_type} (status {status_code}): {detail}",
        error_type=type(exc).__name__,
        status_code=status_code,
        detail=detail,
    )
    upstream_error = APIException(OutboundClientError.public_detail)
    upstream_error.status_code = status.HTTP_502_BAD_GATEWAY
    upstream_error.default_code = "upstream_service_error"
    return upstream_error


def _status_code_name(status_code: int) -> str:
    """The status as a code name, the way every service in the project spells it."""
    try:
        return HTTPStatus(status_code).phrase.lower().replace(" ", "_")
    except ValueError:
        # A status outside the standard table: there is no phrase to name it with.
        return "client_error"


def _outbound_client_error_as_api_exception(exc: OutboundClientError) -> APIException:
    """Translate an error of an outbound service client (`tables.clients`) into a DRF exception.

    The status code is the client error's own. The message is the error class's
    static `public_detail`: `detail` can carry the upstream response body, which
    goes to the server log only.
    """
    logger.warning(
        "Outbound service call failed: {error_type}: {detail}",
        error_type=type(exc).__name__,
        detail=exc.detail,
    )
    api_exception = APIException(exc.public_detail)
    api_exception.status_code = exc.status_code
    api_exception.default_code = exc.code
    return api_exception


def _is_database_pool_exhausted(exc: Exception) -> bool:
    """Tell whether `exc` is the pool's timeout waiting for a free connection.

    Django re-raises driver errors as its own `OperationalError` with the original as
    `__cause__`; a `PoolTimeout` raised outside Django's wrapper arrives as it is.
    """
    return isinstance(exc, PoolTimeout) or (
        isinstance(exc, OperationalError) and isinstance(exc.__cause__, PoolTimeout)
    )


def _log_unhandled_exception(exc: Exception, request, response) -> None:
    """Log the traceback of an exception answered with the generic 500.

    Returning a response stops DRF from re-raising, so Django would log only
    the status line. Django's own request logger records it with the
    traceback, and marks the response as logged so that line is not repeated.
    It goes through stdlib `log_response` rather than loguru on purpose: only
    that call marks the response as logged, so a loguru call would leave
    Django to repeat the line.
    """
    path = request.path if request is not None else "unknown path"
    log_response(
        "Internal Server Error: %s",
        path,
        response=response,
        request=request,
        exception=exc,
    )


def custom_exception_handler(exc, context):
    """Render every exception as the project's `{status_code, code, message}` envelope."""

    # Imported here, not at module level: the secrets package imports the models,
    # and this util must stay importable without the app registry or a cycle via tables.
    from tables.services.secrets.exceptions import (
        ModelEndpointNotSettableError,
        SecretUseDeniedError,
        SecretValueRejectedError,
    )

    # DRF's own `exception_handler()` converts Django's `Http404`/
    # `PermissionDenied` into `NotFound`/`PermissionDenied` APIExceptions,
    # but only on its own local `exc` binding -- the caller's `exc` here is
    # left untouched. Without mirroring that conversion, the `isinstance`
    # check below always misses for these two (e.g. `get_object_or_404()`
    # on a queryset the caller isn't allowed to see), and a correct 404/403
    # response falls through to the generic 500 branch.
    if isinstance(exc, Http404):
        exc = NotFound(*exc.args)
    elif isinstance(exc, PermissionDenied):
        exc = DRFPermissionDenied(*exc.args)
    elif isinstance(
        exc, (SecretUseDeniedError, SecretValueRejectedError, ModelEndpointNotSettableError)
    ):
        # A domain error raised by a secret check. Rendered as the field error a
        # serializer would report, so the 400 message names the field.
        exc = ValidationError(exc.field_errors())
    elif isinstance(exc, ClientError):
        exc = client_error_as_api_exception(exc)
    elif isinstance(exc, OutboundClientError):
        exc = _outbound_client_error_as_api_exception(exc)
    elif _is_database_pool_exhausted(exc):
        logger.warning("No pooled database connection freed up in time: {}", exc)
        exc = DatabasePoolExhaustedError()

    response = exception_handler(exc, context)

    if isinstance(exc, APIException):
        detail = exc.detail if exc.detail else exc.default_detail
        response.data = {
            "status_code": exc.status_code,
            "code": exc.default_code,
            "message": flatten_error_detail(detail),
        }
        errors = getattr(exc, "errors", None)
        if isinstance(errors, list):
            response.data["errors"] = errors
        for name, value in getattr(exc, "headers", {}).items():
            response[name] = value
        extra_response_data = getattr(exc, "extra_response_data", None)
        if isinstance(extra_response_data, dict):
            # Extra keys never replace the envelope's own.
            response.data = {**extra_response_data, **response.data}
        return response

    if not DEBUG:
        # The client gets a generic message: the exception text can carry
        # internals such as database driver errors.
        response = JsonResponse(
            {
                "status_code": 500,
                "code": exc.__class__.__name__,
                "message": "Unpredictable error",
            },
            status=500,
        )
        _log_unhandled_exception(exc, context.get("request"), response)
        return response

    return response
