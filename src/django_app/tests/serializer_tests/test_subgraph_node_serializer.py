import pytest
from rest_framework import status

from tables.models import Graph
from tables.models.graph_models import SubGraphNode

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.mark.django_db
@pytest.mark.parametrize("target_in_recycle_bin", [False, True])
def test_subgraph_node_endpoint_returns_target_detail_only_while_target_is_active(
    client_as, admin_acme, acme, target_in_recycle_bin
):
    parent_graph = Graph.objects.create(name="subgraph-parent-flow", org=acme)
    target_graph = Graph.objects.create(
        name="subgraph-target-flow", description="target description", org=acme
    )
    subgraph_node = SubGraphNode.objects.create(
        graph=parent_graph, subgraph=target_graph, node_name="subgraph_node"
    )
    if target_in_recycle_bin:
        target_graph.delete()
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = client.get(f"/api/subgraph-nodes/{subgraph_node.id}/")

    assert response.status_code == status.HTTP_200_OK, response.content
    detail = response.data["subgraph_detail"]
    if target_in_recycle_bin:
        assert (response.data["subgraph"], detail) == (None, None)
    else:
        assert response.data["subgraph"] == target_graph.id
        assert (detail["id"], detail["name"], detail["description"]) == (
            target_graph.id,
            "subgraph-target-flow",
            "target description",
        )
