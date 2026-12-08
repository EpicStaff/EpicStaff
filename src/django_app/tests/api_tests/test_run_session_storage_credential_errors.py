"""A run whose storage account cannot be issued answers with the storage error's own code.

The flow's Python node always uses storage, so every run of it mints a temporary account.
Only the storage server's admin API is replaced.
"""

from unittest import mock

import pytest
from django.urls import reverse
from rest_framework import status

from storage_credentials.services.org_credential_store import org_credential_store
from tables.models import Session
from tests.error_envelope import error_codes
from tests.plugins_tests.service_account_helpers import runnable_graph
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = [pytest.mark.django_db]

GATEWAY = "storage_credentials.services.session_credential_service.StorageAdminGateway"


@pytest.fixture
def client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.pk))
    return client


@pytest.fixture
def graph(acme):
    return runnable_graph("Weather forecast", acme)


@pytest.fixture
def unreachable_storage_server():
    gateway = mock.AsyncMock()
    gateway.create_service_account.side_effect = ConnectionError("storage server unreachable")
    with mock.patch(GATEWAY, return_value=gateway):
        yield gateway


def _run(client, graph):
    return client.post(reverse("run-session"), {"graph_id": graph.pk, "variables": {}}, format="json")


def test_an_org_without_its_storage_credential_gets_the_missing_credential_code(
    client, graph, redis_client_mock
):
    response = _run(client, graph)

    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR, response.content
    assert error_codes(response.json()) == ["org_storage_credential_missing"]
    assert Session.objects.get(graph=graph).status == Session.SessionStatus.ERROR
    redis_client_mock.publish.assert_not_called()


def test_a_storage_server_failure_still_gets_the_temporary_issue_code(
    client, graph, acme, redis_client_mock, unreachable_storage_server
):
    org_credential_store.save(org=acme, access_key="org-access", secret_key="org-secret")

    response = _run(client, graph)

    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR, response.content
    assert error_codes(response.json()) == ["temporary_credential_issue_error"]
    assert Session.objects.get(graph=graph).status == Session.SessionStatus.ERROR
    redis_client_mock.publish.assert_not_called()
