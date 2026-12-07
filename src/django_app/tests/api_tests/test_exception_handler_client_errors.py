import json

import httpx
import pytest
from foundation.transport.http import errors

from utils.exception_handler import custom_exception_handler

# What a 5xx body can hold: the upstream service's own internals.
UPSTREAM_INTERNALS = 'psycopg.OperationalError: connection to "sandbox_db" (10.0.0.7) failed'
UPSTREAM_FAILURE_MESSAGE = "An upstream service failed to handle the request."


def _status_error(error_type, status_code, body):
    """Build the error exactly as `foundation.transport.http.Client` raises it."""
    return error_type(body, response=httpx.Response(status_code, text=body))


@pytest.mark.parametrize(
    "error_type,upstream_status,status_code,code",
    [
        (errors.ClientNotFoundError, 404, 404, "not_found"),
        (errors.ClientValidationError, 422, 400, "invalid"),
        (errors.ClientRateLimitError, 429, 429, "throttled"),
        (errors.ClientForbiddenError, 403, 403, "forbidden"),
        (errors.ClientConflictError, 409, 409, "conflict"),
        (errors.ClientHTTPStatusError, 499, 499, "client_error"),
    ],
)
def test_upstream_client_errors_reach_the_caller_with_the_upstream_body(
    error_type, upstream_status, status_code, code
):
    exc = _status_error(error_type, upstream_status, "Sandbox said no.")

    response = custom_exception_handler(exc, {})

    assert response.status_code == status_code
    assert response.data == {
        "status_code": status_code,
        "code": code,
        "message": "Sandbox said no.",
    }


@pytest.mark.parametrize(
    "error_type,status_code",
    [
        (errors.ClientServerError, 500),
        (errors.ClientBadGatewayError, 502),
        (errors.ClientUnavailableError, 503),
    ],
)
def test_upstream_server_failures_render_as_502_without_the_upstream_body(error_type, status_code):
    exc = _status_error(error_type, status_code, UPSTREAM_INTERNALS)

    response = custom_exception_handler(exc, {})

    assert response.status_code == 502
    assert response.data == {
        "status_code": 502,
        "code": "upstream_service_error",
        "message": UPSTREAM_FAILURE_MESSAGE,
    }


def test_upstream_server_failure_envelope_is_not_unwrapped_into_the_message():
    body = json.dumps(
        {"type": "server_error", "errors": [{"code": "unknown", "detail": UPSTREAM_INTERNALS}]}
    )
    exc = _status_error(errors.ClientServerError, 500, body)

    response = custom_exception_handler(exc, {})

    assert response.data["message"] == UPSTREAM_FAILURE_MESSAGE


@pytest.mark.parametrize(
    "error_entries,expected_message",
    [
        pytest.param(
            [{"code": "conflict", "detail": "CustomLibrary(id=3) is still used by a venv.", "attr": None}],
            "CustomLibrary(id=3) is still used by a venv.",
            id="one error",
        ),
        pytest.param(
            [
                {"code": "validation_error", "detail": "name: must not be empty", "attr": "name"},
                {"code": "validation_error", "detail": "libs: must be a list", "attr": "libs"},
            ],
            "name: must not be empty; libs: must be a list",
            id="several errors joined",
        ),
    ],
)
def test_upstream_error_envelope_is_unwrapped_into_its_message(error_entries, expected_message):
    body = json.dumps({"type": "client_error", "errors": error_entries})
    exc = _status_error(errors.ClientConflictError, 409, body)

    response = custom_exception_handler(exc, {})

    assert response.data["message"] == expected_message


def test_unreachable_dependency_renders_as_503():
    exc = errors.ClientConnectionError("The service could not be reached.")

    response = custom_exception_handler(exc, {})

    assert response.status_code == 503
    assert response.data["code"] == "upstream_service_unreachable"


def test_timeout_renders_as_502_without_the_upstream_text():
    response = custom_exception_handler(errors.ClientTimeoutError("Read timed out."), {})

    assert response.status_code == 502
    assert response.data == {
        "status_code": 502,
        "code": "upstream_service_error",
        "message": UPSTREAM_FAILURE_MESSAGE,
    }
