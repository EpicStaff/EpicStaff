"""POST /api/run-session/ answers infrastructure failures as server errors, never as the 400
reserved for a fault in the flow, and never with the failure's own text."""

import pytest
from django.db import connection
from django.urls import reverse
from psycopg_pool import PoolTimeout
from rest_framework import status

from rbac.identity.authentication import JwtOrApiKeyAuthentication
from storage_credentials.exceptions import TemporaryCredentialIssueError
from tables.models import Session
from tables.services.session_manager_service import secret_declaration_validator
from tests.error_envelope import error_codes
from tests.fixtures import *

INTERNAL_TEXT = "relation tables_internal does not exist at 10.0.0.5"


def _pool_timeout(*args, **kwargs):
    """Fail as a query does when no pooled connection frees up in time."""
    with connection.wrap_database_errors:
        raise PoolTimeout("couldn't get a connection after 10.00 sec")


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("failing_target", "failing_method"),
    [
        (JwtOrApiKeyAuthentication, "authenticate"),
        (secret_declaration_validator, "violations"),
    ],
    ids=["authentication", "start_path"],
)
def test_pool_timeout_answers_503_and_starts_nothing(
    auth_client, session_data, redis_client_mock, mocker, failing_target, failing_method
):
    mocker.patch.object(failing_target, failing_method, side_effect=_pool_timeout)

    response = auth_client.post(reverse("run-session"), session_data, format="json")

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE, response.content
    assert response["Retry-After"] == "5"
    assert error_codes(response.json()) == ["database_pool_exhausted"]
    redis_client_mock.publish.assert_not_called()


@pytest.mark.django_db
def test_unexpected_error_while_starting_the_session_answers_the_generic_500(
    auth_client, session_data, redis_client_mock, mocker, monkeypatch
):
    # With DEBUG on the handler leaves the exception to Django instead of rendering the 500.
    monkeypatch.setattr("utils.exception_handler.DEBUG", False)
    mocker.patch.object(
        secret_declaration_validator, "violations", side_effect=RuntimeError(INTERNAL_TEXT)
    )

    response = auth_client.post(reverse("run-session"), session_data, format="json")

    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR, response.content
    # The generic code, never the exception's class name.
    assert error_codes(response.json()) == ["unknown"]
    assert INTERNAL_TEXT.encode() not in response.content
    assert (
        Session.objects.get(graph_id=session_data["graph_id"]).status
        == Session.SessionStatus.ERROR
    )


@pytest.mark.django_db
def test_server_side_domain_error_keeps_its_own_status(
    auth_client, session_data, redis_client_mock, mocker
):
    mocker.patch.object(
        secret_declaration_validator, "violations", side_effect=TemporaryCredentialIssueError()
    )

    response = auth_client.post(reverse("run-session"), session_data, format="json")

    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR, response.content
    assert response.json()["errors"][0]["code"] == "temporary_credential_issue_error"
