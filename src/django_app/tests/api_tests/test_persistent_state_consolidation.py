"""Persistent state belongs to the flow: one GraphOrganization row per graph,
read-only over the API, and Graph.enable_persistent_variables is derived by the
server rather than set by the client."""

import pytest
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from tables.models import Graph, GraphOrganization


@pytest.fixture
def org_client(regular_user, default_org):
    client = APIClient()
    client.force_authenticate(user=regular_user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return client


@pytest.mark.django_db
def test_flow_creation_stores_one_graph_organization_and_ignores_client_flag(
    org_client, default_org
):
    response = org_client.post(
        reverse("graphs-list"),
        {"name": "consolidation flow", "enable_persistent_variables": True},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    graph = Graph.objects.get(id=response.data["id"])
    assert GraphOrganization.objects.filter(graph=graph).count() == 1
    assert graph.org == default_org
    assert graph.enable_persistent_variables is False


@pytest.mark.django_db
def test_graph_organization_endpoint_refuses_writes(org_client):
    response = org_client.post(reverse("graphs-list"), {"name": "ro flow"}, format="json")
    assert response.status_code == status.HTTP_201_CREATED, response.content
    graph_organization = GraphOrganization.objects.get(graph_id=response.data["id"])
    detail = reverse("graphorganization-detail", args=[graph_organization.id])

    # Write verbs are not mapped actions, so HasOrgPermission default-denies (403)
    # before DRF would reach method-not-allowed (405).
    patched = org_client.patch(detail, {"persistent_variables": {"x": 1}}, format="json")

    assert patched.status_code in (
        status.HTTP_403_FORBIDDEN,
        status.HTTP_405_METHOD_NOT_ALLOWED,
    ), patched.content
    graph_organization.refresh_from_db()
    assert graph_organization.persistent_variables != {"x": 1}
    assert org_client.get(detail).status_code == status.HTTP_200_OK
