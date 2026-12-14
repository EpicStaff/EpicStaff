"""Version restore replays recorded node authors; a flow created from a version is authored
by the acting user. Import and copy authorship live in `test_last_edit_import_copy.py`."""

import pytest
from django.urls import reverse
from rest_framework import status

from rbac.governance.memberships import MembershipManagementService
from rbac.models import OrganizationUser
from tables.graph_versioning.services import GraphVersioningService
from tables.import_export.strategies.nodes.node_maps import NODE_RELATIONS
from tables.models import Graph
from tables.models.graph_models import (
    AgentNode,
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    DecisionTableNode,
    EndNode,
    FileExtractorNode,
    GraphNote,
    HumanApprovalNode,
    KeyValueNode,
    KnowledgeNode,
    PythonNode,
    ScheduleTriggerNode,
    StartNode,
    SubGraphNode,
    TaskNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.models.python_models import PythonCode
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

UNKNOWN_USER_ID = 987654321


@pytest.fixture(autouse=True)
def _telegram_registration_mocked(mock_telegram_service):
    return mock_telegram_service


def _python_code() -> PythonCode:
    return PythonCode.objects.create(code="def main(): return 1", entrypoint="main")


def _create_every_node_type(graph: Graph, author) -> list:
    """Create one node of every authored node type in `graph`, authored by `author`."""
    return [
        StartNode.objects.create(graph=graph, variables={}, created_by=author),
        EndNode.objects.create(graph=graph, output_map={}, created_by=author),
        GraphNote.objects.create(graph=graph, content="note", created_by=author),
        KeyValueNode.objects.create(graph=graph, node_name="key value", created_by=author),
        WebhookTriggerNode.objects.create(
            graph=graph, node_name="webhook", python_code=_python_code(), created_by=author
        ),
        ScheduleTriggerNode.objects.create(graph=graph, node_name="schedule", created_by=author),
        TelegramTriggerNode.objects.create(graph=graph, node_name="telegram", created_by=author),
        AgentNode.objects.create(graph=graph, node_name="agent", created_by=author),
        TaskNode.objects.create(graph=graph, node_name="task", created_by=author),
        PythonNode.objects.create(
            graph=graph, node_name="python", python_code=_python_code(), created_by=author
        ),
        KnowledgeNode.objects.create(graph=graph, node_name="knowledge", created_by=author),
        FileExtractorNode.objects.create(graph=graph, node_name="extractor", created_by=author),
        AudioTranscriptionNode.objects.create(
            graph=graph, node_name="transcription", created_by=author
        ),
        SubGraphNode.objects.create(graph=graph, node_name="subgraph", created_by=author),
        DecisionTableNode.objects.create(graph=graph, node_name="decision", created_by=author),
        ClassificationDecisionTableNode.objects.create(
            graph=graph, node_name="classification", created_by=author
        ),
        HumanApprovalNode.objects.create(graph=graph, node_name="approval", created_by=author),
    ]


def _graph_nodes(graph: Graph) -> list:
    return [
        node
        for relation_name in NODE_RELATIONS.values()
        for node in getattr(graph, relation_name).all()
    ]


def _node_authors(graph: Graph) -> dict[str, int | None]:
    return {f"{type(node).__name__}#{node.pk}": node.created_by_id for node in _graph_nodes(graph)}


def _client_in(client_as, user, org):
    client = client_as(user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


def _restore(client, version, graph: Graph):
    graph.refresh_from_db()
    return client.post(
        reverse("graph-versions-restore", args=[version.id]),
        {"save_version": graph.save_version},
        format="json",
    )


@pytest.fixture
def source_flow(acme, member_only):
    """A flow of acme holding every node type, all authored by `member_only`."""
    graph = Graph.objects.create(
        name="authored-flow",
        org=acme,
        metadata={"nodes": [], "edges": []},
        created_by=member_only,
    )
    _create_every_node_type(graph, member_only)
    return graph


@pytest.mark.django_db
@pytest.mark.parametrize(
    "author_removed_from_org", [False, True], ids=["still-a-member", "former-member"]
)
def test_version_restore_replays_node_authors_who_are_still_members(
    client_as, admin_acme, member_only, acme, source_flow, author_removed_from_org
):
    version = GraphVersioningService().save_version(graph=source_flow, name="v1")
    if author_removed_from_org:
        MembershipManagementService().remove_member(
            actor=admin_acme,
            membership_id=OrganizationUser.objects.get(user=member_only, org=acme).id,
        )

    response = _restore(_client_in(client_as, admin_acme, acme), version, source_flow)

    assert response.status_code == status.HTTP_200_OK, response.content
    node_authors = _node_authors(source_flow)
    assert len(node_authors) == len(NODE_RELATIONS)
    expected_author_id = None if author_removed_from_org else member_only.id
    assert set(node_authors.values()) == {expected_author_id}
    source_flow.refresh_from_db()
    assert source_flow.created_by_id != admin_acme.id


@pytest.mark.django_db
def test_graph_from_version_is_authored_with_acting_user(
    client_as, admin_acme, member_only, acme, source_flow
):
    version = GraphVersioningService().save_version(graph=source_flow, name="v1")

    response = _client_in(client_as, admin_acme, acme).post(
        reverse("graph-versions-create-graph", args=[version.id])
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    new_graph = Graph.objects.get(pk=response.data["graph_id"])
    assert new_graph.created_by_id == admin_acme.id
    node_authors = _node_authors(new_graph)
    assert len(node_authors) == len(NODE_RELATIONS)
    assert set(node_authors.values()) == {admin_acme.id}
    assert source_flow.created_by_id == member_only.id


@pytest.mark.django_db
@pytest.mark.parametrize("stored_author", ["other-user", "unknown-user"])
def test_version_restore_ignores_author_stored_in_snapshot_nodes(
    client_as, admin_acme, member_only, acme, source_flow, stored_author
):
    """Only `node_authorship` may name node authors; a snapshot node dict naming one is ignored."""
    stored_author_id = member_only.id if stored_author == "other-user" else UNKNOWN_USER_ID
    version = GraphVersioningService().save_version(graph=source_flow, name="v1")
    for node_data in version.snapshot["nodes"]:
        node_data["created_by"] = stored_author_id
    del version.snapshot["node_authorship"]
    version.save(update_fields=["snapshot"])

    response = _restore(_client_in(client_as, admin_acme, acme), version, source_flow)

    assert response.status_code == status.HTTP_200_OK, response.content
    node_authors = _node_authors(source_flow)
    assert len(node_authors) == len(NODE_RELATIONS)
    assert set(node_authors.values()) == {None}
