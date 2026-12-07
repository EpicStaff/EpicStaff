"""A version moved into a new flow by a recycle-bin restore can still be rolled back to.

Restoring a version whose flow is in the bin makes a new flow from its snapshot and moves
the version into that flow's history. Rolling the new flow back to it from Version history
then rebuilds the snapshot's nodes in the new flow, though the snapshot was taken of another.
"""

import pytest

from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph, PythonCode, StartNode
from tables.models.graph_models import Edge, PythonNode
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

FLOWS_URL = "/api/graphs/"
FLOW_VERSIONS_URL = "/api/graph-versions/"
FLOW_VERSIONS_BIN_URL = "/api/flow-versions-bin/"


@pytest.fixture
def admin_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


def _python_node(flow: Graph, name: str) -> PythonNode:
    return PythonNode.objects.create(
        graph=flow,
        node_name=name,
        python_code=PythonCode.objects.create(code="def main(**kwargs):\n    return 1\n"),
    )


def _node_layout(flow: Graph) -> tuple[int, list[str], int]:
    return (
        StartNode.objects.filter(graph=flow).count(),
        sorted(PythonNode.objects.filter(graph=flow).values_list("node_name", flat=True)),
        Edge.objects.filter(graph=flow).count(),
    )


def test_roll_back_to_a_version_moved_into_a_new_flow(admin_client, acme):
    flow = Graph.objects.create(org=acme, name="Orders")
    start = StartNode.objects.create(graph=flow, variables={})
    work = _python_node(flow, "work")
    Edge.objects.create(graph=flow, start_node_id=start.id, end_node_id=work.id)
    version = GraphVersioningService().save_version(flow, name="Two nodes")
    assert admin_client.delete(f"{FLOWS_URL}{flow.pk}/").status_code == 204
    bin_restore = admin_client.post(f"{FLOW_VERSIONS_BIN_URL}{version.pk}/restore/")
    assert bin_restore.status_code == 200, bin_restore.content
    new_flow = Graph.objects.get(pk=bin_restore.json()["created_flow"]["id"])
    # The new flow drifts from the version before the roll back.
    _python_node(new_flow, "added later")
    new_flow.refresh_from_db()

    response = admin_client.post(
        f"{FLOW_VERSIONS_URL}{version.pk}/restore/",
        {"save_version": new_flow.save_version},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert response.json()["graph_id"] == new_flow.pk
    assert _node_layout(new_flow) == (1, ["work"], 1)
    assert Graph.all_objects.get(pk=flow.pk).active is False
