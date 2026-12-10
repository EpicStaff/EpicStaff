"""Cross-org reference rejection for AgentNode/TaskNode (security regression tests).

`agent_definition`, `surface_list`, and `graph` on AgentNodeSerializer /
TaskNodeSerializer used plain (unscoped) PrimaryKeyRelatedField via
`fields = "__all__"`, so a pk from another org was silently accepted — most
notably `agent_definition` with an empty `surface_list`, which no existing
validator caught. Each of the three FKs must now be rejected exactly like a
non-existent pk (no cross-org existence leak), and same-org references must
keep working.
"""

import pytest
from rest_framework.test import APIClient

from agents.models import AgentDefinition
from agents.models.surface_models import Surface
from tables.models.graph_models import AgentNode, Graph, TaskNode
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole


NODES = {
    "tasknode": ("/api/tasknodes/", TaskNode),
    "agentnode": ("/api/agentnodes/", AgentNode),
}
EACH_NODE = pytest.mark.parametrize("node_kind", list(NODES))


@pytest.fixture
def role_admin(db):
    return Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


@pytest.fixture
def client_a(db, django_user_model, org_a, role_admin):
    user = django_user_model.objects.create_user(
        email="admin_a@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=role_admin)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org_a.id))
    return client


def _rejected(resp):
    return resp.status_code == 400 and "does not exist" in str(resp.data)


# reference -> body(own_graph, foreign_org)
FOREIGN_REFERENCES = {
    "agent_definition": lambda graph, org: {
        "graph": graph.id,
        "agent_definition": AgentDefinition.objects.create(name="adb", org=org).id,
    },
    "surface_list": lambda graph, org: {
        "graph": graph.id,
        "surface_list": [Surface.objects.create(name="sb", org=org).id],
    },
    "graph": lambda graph, org: {
        "graph": Graph.objects.create(name="b-graph", org=org).id
    },
}


@pytest.mark.django_db
@EACH_NODE
@pytest.mark.parametrize("reference", list(FOREIGN_REFERENCES))
def test_create_with_another_orgs_reference_is_rejected(
    client_a, org_a, org_b, node_kind, reference
):
    url, model = NODES[node_kind]
    graph = Graph.objects.create(name="a-graph", org=org_a)

    resp = client_a.post(url, FOREIGN_REFERENCES[reference](graph, org_b), format="json")

    assert _rejected(resp), resp.data
    assert not model.objects.filter(graph__org__in=[org_a, org_b]).exists()


@pytest.mark.django_db
@EACH_NODE
def test_update_to_another_orgs_agent_definition_is_rejected(
    client_a, org_a, org_b, node_kind
):
    url, model = NODES[node_kind]
    node = model.objects.create(
        graph=Graph.objects.create(name="a-graph", org=org_a), node_name="n"
    )
    foreign = AgentDefinition.objects.create(name="adb", org=org_b)

    resp = client_a.patch(f"{url}{node.id}/", {"agent_definition": foreign.id}, format="json")

    assert _rejected(resp), resp.data
    node.refresh_from_db()
    assert node.agent_definition_id is None


@pytest.mark.django_db
@EACH_NODE
def test_create_with_same_org_references_is_stored(client_a, org_a, node_kind):
    url, model = NODES[node_kind]
    graph = Graph.objects.create(name="a-graph", org=org_a)
    agent_definition = AgentDefinition.objects.create(name="ada", org=org_a)
    surface = Surface.objects.create(name="sa", org=org_a)

    resp = client_a.post(
        url,
        {
            "graph": graph.id,
            "agent_definition": agent_definition.id,
            "surface_list": [surface.id],
        },
        format="json",
    )

    assert resp.status_code == 201, resp.data
    node = model.objects.get(id=resp.data["id"])
    assert node.agent_definition_id == agent_definition.id
    assert list(node.surface_list.values_list("id", flat=True)) == [surface.id]
