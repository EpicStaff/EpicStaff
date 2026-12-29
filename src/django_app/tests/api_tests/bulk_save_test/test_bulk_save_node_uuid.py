"""Node uuid through bulk save: create input, update immutability, uniqueness inside the graph."""

from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from rbac.models import OrganizationUser
from tables.models import Graph
from tables.models.base_models import NodeIdentityMixin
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
from tables.services.graph_bulk_save_service.node_uuid_validator import (
    DUPLICATE_UUID_MESSAGE,
    TAKEN_UUID_MESSAGE,
)
from tables.services.graph_bulk_save_service.registry import NODE_TYPE_REGISTRY
from tests.error_envelope import details_by_attr
from tests.fixtures import *  # noqa: F401,F403
from tests.graph_node_builders import create_node
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

_PYTHON_CODE_DATA = {"code": "def main(): return 42", "entrypoint": "main", "libraries": []}

# The smallest valid bulk-save item of each node type, apart from `graph`.
_NODE_PAYLOADS = {
    PythonNode: {"python_code": _PYTHON_CODE_DATA},
    FileExtractorNode: {"node_name": "file extractor"},
    KeyValueNode: {"node_name": "key value"},
    AudioTranscriptionNode: {"node_name": "audio transcription"},
    StartNode: {"variables": {}},
    EndNode: {"output_map": {"context": "variables"}},
    SubGraphNode: {"node_name": "subgraph"},
    ClassificationDecisionTableNode: {"node_name": "classification decision table"},
    DecisionTableNode: {"node_name": "decision table"},
    GraphNote: {"content": "note", "metadata": {}},
    KnowledgeNode: {"node_name": "knowledge"},
    WebhookTriggerNode: {
        "node_name": "webhook trigger",
        "python_code": _PYTHON_CODE_DATA,
        "metadata": {},
    },
    TelegramTriggerNode: {"node_name": "telegram trigger", "fields": []},
    ScheduleTriggerNode: {"node_name": "schedule trigger"},
    TaskNode: {"node_name": "task"},
    AgentNode: {"node_name": "agent"},
    # Its approver ids depend on the flow's org: _node_payload adds them.
    HumanApprovalNode: {"node_name": "human approval", "message": "Approve?"},
}

_NODE_CONFIGS = pytest.mark.parametrize(
    "config", NODE_TYPE_REGISTRY, ids=[config.list_key for config in NODE_TYPE_REGISTRY]
)


def _save_url(graph_id: int) -> str:
    return reverse("graphs-save-flow", args=[graph_id])


def _node_payload(model, graph: Graph, **overrides) -> dict:
    payload = {"graph": graph.id, **_NODE_PAYLOADS[model]}
    if model is HumanApprovalNode:
        payload["approver_user_ids"] = list(
            OrganizationUser.objects.filter(org_id=graph.org_id).values_list("user_id", flat=True)[:1]
        )
    return {**payload, **overrides}


def _save(client, graph: Graph, **lists):
    payload = {"save_version": graph.save_version, **lists}
    return client.post(_save_url(graph.id), payload, format="json")


def _uuid_error(response, list_key: str, index: int = 0) -> list:
    """The details the error answer gives for the `uuid` of the item at `index` of `list_key`."""
    return details_by_attr(response.data).get(f"{list_key}.{index}.uuid", [])


def _all_active_node_count(graph: Graph) -> int:
    return sum(config.model_class.objects.filter(graph=graph).count() for config in NODE_TYPE_REGISTRY)


def test_registry_covers_every_node_model_with_a_uuid():
    # The validator maps deleted ids to models through the registry.
    assert {config.model_class for config in NODE_TYPE_REGISTRY} == set(
        NodeIdentityMixin.get_node_models()
    )


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@_NODE_CONFIGS
def test_create_stores_and_returns_client_uuid(auth_client, graph, config):
    client_uuid = uuid4()

    response = _save(
        auth_client,
        graph,
        **{config.list_key: [_node_payload(config.model_class, graph, uuid=str(client_uuid))]},
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    node = config.model_class.objects.get(graph=graph)
    assert node.uuid == client_uuid
    assert [item["uuid"] for item in response.data[config.list_key]] == [str(client_uuid)]


# ---------------------------------------------------------------------------
# Update
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_update_accepts_unchanged_uuid(auth_client, graph):
    note = create_node(GraphNote, graph)

    response = _save(
        auth_client,
        graph,
        graph_note_list=[_node_payload(GraphNote, graph, id=note.id, uuid=str(note.uuid))],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    stored_uuid = note.uuid
    note.refresh_from_db()
    assert note.uuid == stored_uuid


@pytest.mark.django_db
@pytest.mark.parametrize("sent", ["fresh", "another_nodes"])
def test_update_with_changed_uuid_returns_400(auth_client, graph, sent):
    note = create_node(GraphNote, graph)
    other_note = create_node(GraphNote, graph)
    stored_uuid = note.uuid
    save_version = graph.save_version
    sent_uuid = uuid4() if sent == "fresh" else other_note.uuid

    response = _save(
        auth_client,
        graph,
        graph_note_list=[_node_payload(GraphNote, graph, id=note.id, uuid=str(sent_uuid))],
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert _uuid_error(response, "graph_note_list")
    note.refresh_from_db()
    assert note.uuid == stored_uuid
    graph.refresh_from_db()
    assert graph.save_version == save_version


# ---------------------------------------------------------------------------
# Uniqueness inside the graph
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "second_list_key", ["graph_note_list", "python_node_list"], ids=["same-list", "across-types"]
)
def test_duplicate_uuid_in_one_request_returns_400(auth_client, graph, second_list_key):
    shared_uuid = str(uuid4())
    second_model = GraphNote if second_list_key == "graph_note_list" else PythonNode
    lists = {"graph_note_list": [_node_payload(GraphNote, graph, uuid=shared_uuid)]}
    lists.setdefault(second_list_key, []).append(
        _node_payload(second_model, graph, uuid=shared_uuid)
    )

    response = _save(auth_client, graph, **lists)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert _uuid_error(response, "graph_note_list", index=0) == [DUPLICATE_UUID_MESSAGE]
    second_index = 1 if second_list_key == "graph_note_list" else 0
    assert _uuid_error(response, second_list_key, index=second_index) == [DUPLICATE_UUID_MESSAGE]
    assert shared_uuid not in response.content.decode()
    assert _all_active_node_count(graph) == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "existing_model", [PythonNode, GraphNote], ids=["same-table", "other-table"]
)
def test_uuid_of_an_existing_node_in_any_table_returns_400(auth_client, graph, existing_model):
    existing_node = create_node(existing_model, graph)
    save_version = graph.save_version

    response = _save(
        auth_client,
        graph,
        python_node_list=[_node_payload(PythonNode, graph, uuid=str(existing_node.uuid))],
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert _uuid_error(response, "python_node_list") == [TAKEN_UUID_MESSAGE]
    assert _all_active_node_count(graph) == 1
    graph.refresh_from_db()
    assert graph.save_version == save_version


@pytest.mark.django_db
def test_uuid_of_a_soft_deleted_node_is_accepted(auth_client, graph):
    soft_deleted_note = create_node(GraphNote, graph)
    GraphNote.all_objects.filter(id=soft_deleted_note.id).update(
        active=False, soft_deleted_at=timezone.now()
    )

    response = _save(
        auth_client,
        graph,
        python_node_list=[_node_payload(PythonNode, graph, uuid=str(soft_deleted_note.uuid))],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert PythonNode.objects.get(graph=graph).uuid == soft_deleted_note.uuid


@pytest.mark.django_db
def test_uuid_of_a_node_deleted_in_the_same_request_is_accepted(auth_client, graph):
    deleted_note = create_node(GraphNote, graph)

    response = _save(
        auth_client,
        graph,
        python_node_list=[_node_payload(PythonNode, graph, uuid=str(deleted_note.uuid))],
        deleted={"graph_note_ids": [deleted_note.id]},
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert not GraphNote.objects.filter(id=deleted_note.id).exists()
    assert PythonNode.objects.get(graph=graph).uuid == deleted_note.uuid


@pytest.mark.django_db
def test_uuid_of_a_node_in_another_org_is_accepted_and_leaks_nothing(
    client_as, admin_acme, acme, beta
):
    acme_graph = Graph.objects.create(name="acme flow", org=acme)
    beta_graph = Graph.objects.create(name="beta flow", org=beta)
    beta_note = create_node(GraphNote, beta_graph, content="beta secret note")
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = _save(
        client,
        acme_graph,
        graph_note_list=[_node_payload(GraphNote, acme_graph, uuid=str(beta_note.uuid))],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert "beta secret note" not in response.content.decode()
    acme_note = GraphNote.objects.get(graph=acme_graph)
    assert acme_note.uuid == beta_note.uuid
    assert acme_note.content == "note"
    beta_note.refresh_from_db()
    assert beta_note.graph_id == beta_graph.id
    assert beta_note.content == "beta secret note"
