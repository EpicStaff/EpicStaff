"""A caller who can delete sessions in one org and only run flows in another
must not be able to link a session of the second org under a session of the
first, because deleting the parent cascades to its sub-sessions."""

import pytest
from django.urls import reverse
from rest_framework import status

from rbac.models import OrganizationUser, Role, RolePermission
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, Session
from tests.helpers import start_to_end_graph
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def acme_admin_with_beta_runner(admin_acme, beta):
    """Org Admin (FLOWS DELETE) in Acme; in Beta a custom role that may only read and run flows."""
    runner = Role.objects.create(name="beta flow runner", org=beta, is_built_in=False)
    RolePermission.objects.create(
        role=runner,
        resource_type=ResourceType.FLOWS,
        permissions=int(Permission.READ | Permission.USE),
    )
    OrganizationUser.objects.create(user=admin_acme, org=beta, role=runner)
    return admin_acme


@pytest.fixture
def acme_session(acme):
    graph = Graph.objects.create(name="acme parent flow", org=acme)
    return Session.objects.create(graph=graph, status=Session.SessionStatus.END)


@pytest.fixture
def beta_graph(beta):
    return start_to_end_graph("beta child flow", beta)


@pytest.mark.django_db
def test_cannot_link_other_org_run_under_own_org_session(
    client_as, acme_admin_with_beta_runner, beta, beta_graph, acme_session, redis_client_mock
):
    """Unlike run_session_parent_org_test, the caller here can see the parent: Admin in
    Acme (owns the parent session) and a flow runner in Beta (may run the child flow). Being a
    member of both orgs must still not allow linking across them."""
    client = client_as(acme_admin_with_beta_runner)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(beta.id))

    response = client.post(
        reverse("run-session"),
        {"graph_id": beta_graph.pk, "variables": {}, "parent_session_id": acme_session.pk},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert response.data["errors"][0]["code"] == "parent_session_not_found"
    assert not Session.objects.filter(graph=beta_graph).exists()

