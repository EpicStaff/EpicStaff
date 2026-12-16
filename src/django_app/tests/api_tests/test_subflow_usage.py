import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from rbac.models import OrganizationUser
from tables.models import Graph
from tables.models.graph_models import SubGraphNode

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def admin_beta(db, django_user_model, beta, role_org_admin):
    """Org Admin (built-in) of Beta only."""
    user = django_user_model.objects.create_user(
        email="admin-beta-subflow@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=beta, role=role_org_admin)
    return user


@pytest.fixture
def target_graph(acme):
    """The graph whose subflow-usage we query."""
    return Graph.objects.create(name="target-flow", org=acme)


@pytest.fixture
def parent_graph_a(acme):
    return Graph.objects.create(name="parent-a", org=acme)


@pytest.fixture
def parent_graph_b(acme):
    return Graph.objects.create(name="parent-b", org=acme)


def _url(graph_id):
    return reverse("graphs-subflow-usage", args=[graph_id])


@pytest.mark.django_db
def test_lists_each_live_parent_flow_once(
    client_as, admin_acme, acme, target_graph, parent_graph_a, parent_graph_b
):
    binned_parent = Graph.objects.create(name="parent-binned-node", org=acme)
    SubGraphNode.all_objects.create(graph=parent_graph_a, subgraph=target_graph)
    SubGraphNode.all_objects.create(graph=parent_graph_a, subgraph=target_graph)
    SubGraphNode.all_objects.create(graph=parent_graph_b, subgraph=target_graph)
    SubGraphNode.all_objects.create(
        graph=binned_parent,
        subgraph=target_graph,
        active=False,
        soft_deleted_at=timezone.now(),
    )
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = client.get(_url(target_graph.id))

    assert response.status_code == status.HTTP_200_OK
    assert sorted(response.data["parent_flow_ids"]) == sorted(
        [parent_graph_a.id, parent_graph_b.id]
    )


@pytest.mark.django_db
def test_another_orgs_flow_is_404(client_as, admin_beta, beta, target_graph):
    client = client_as(admin_beta)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(beta.id))

    response = client.get(_url(target_graph.id))

    assert response.status_code == status.HTTP_404_NOT_FOUND
