import pytest
from django.urls import reverse
from rest_framework import status

from tables.models.graph_models import (
    DecisionTableNode,
    Edge,
    Graph,
    PythonNode,
)
from tests.fixtures import *  # noqa: F401,F403


def _save_url(graph_id: int) -> str:
    return reverse("graphs-save-flow", args=[graph_id])


# PythonNodeSerializer.python_code is a nested serializer — always pass a dict.
_PYTHON_CODE_DATA = {
    "code": "def main(): return 42",
    "entrypoint": "main",
    "libraries": [],
}


@pytest.mark.django_db
def test_create_python_node(auth_client, graph):
    payload = {
        "save_version": graph.save_version,
        "python_node_list": [
            {"graph": graph.id, "python_code": _PYTHON_CODE_DATA},
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    node = PythonNode.objects.get(graph=graph)
    assert node.python_code.code == "def main(): return 42"


@pytest.mark.django_db
def test_update_python_node(auth_client, graph, python_node):
    payload = {
        "save_version": graph.save_version,
        "python_node_list": [
            {
                "id": python_node.id,
                "graph": graph.id,
                "python_code": _PYTHON_CODE_DATA,
                "node_name": "updated_python_node",
            },
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    python_node.refresh_from_db()
    assert python_node.node_name == "updated_python_node"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "fixture_name, deleted_key, model",
    [
        ("python_node", "python_node_ids", PythonNode),
        ("decision_table_node", "decision_table_node_ids", DecisionTableNode),
        ("edge", "edge_ids", Edge),
    ],
)
def test_deleted_ids_are_removed(
    request, auth_client, graph, fixture_name, deleted_key, model
):
    row = request.getfixturevalue(fixture_name)
    payload = {"save_version": graph.save_version, "deleted": {deleted_key: [row.id]}}

    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert not model.objects.filter(id=row.id).exists()


@pytest.mark.django_db
def test_create_edge_with_real_node_ids(auth_client, graph, python_node, start_node):
    payload = {
        "save_version": graph.save_version,
        "edge_list": [
            {
                "graph": graph.id,
                "start_node_id": start_node.id,
                "end_node_id": python_node.id,
            }
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert Edge.objects.filter(
        graph=graph, start_node_id=start_node.id, end_node_id=python_node.id
    ).exists()


@pytest.mark.django_db
def test_create_edge_with_temp_id(auth_client, graph, start_node):
    """New PythonNode created in same request; edge references it via temp_id."""
    temp_id = "cccc0000-0000-0000-0000-000000000002"
    payload = {
        "save_version": graph.save_version,
        "python_node_list": [
            {
                "graph": graph.id,
                "python_code": _PYTHON_CODE_DATA,
                "temp_id": temp_id,
            },
        ],
        "edge_list": [
            {
                "graph": graph.id,
                "start_temp_id": temp_id,
                "end_node_id": start_node.id,
            }
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    new_node = PythonNode.objects.get(graph=graph)
    assert Edge.objects.filter(
        graph=graph, start_node_id=new_node.id, end_node_id=start_node.id
    ).exists()


@pytest.mark.django_db
def test_create_update_delete_in_one_request(
    auth_client, graph, python_node, task_node
):
    payload = {
        "save_version": graph.save_version,
        "python_node_list": [
            {"graph": graph.id, "python_code": _PYTHON_CODE_DATA},
        ],
        "task_node_list": [
            {
                "id": task_node.id,
                "graph": graph.id,
                "node_name": "task_node_renamed",
            }
        ],
        "deleted": {"python_node_ids": [python_node.id]},
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert not PythonNode.objects.filter(id=python_node.id).exists()
    assert PythonNode.objects.filter(graph=graph).count() == 1  # only the newly created
    task_node.refresh_from_db()
    assert task_node.node_name == "task_node_renamed"


@pytest.mark.django_db
def test_update_of_unknown_node_id_is_rejected(auth_client, graph):
    payload = {
        "save_version": graph.save_version,
        "python_node_list": [
            {"id": 99999, "graph": graph.id, "python_code": _PYTHON_CODE_DATA},
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert any(str(item["attr"]).startswith("python_node_list.") for item in response.data["errors"])
    assert not PythonNode.objects.filter(graph=graph).exists()


@pytest.mark.django_db
def test_delete_node_from_different_graph_is_rejected(auth_client, graph, python_code):
    other_graph = Graph.objects.create(name="other_graph", org=graph.org)
    other_node = PythonNode.objects.create(graph=other_graph, python_code=python_code)

    payload = {
        "save_version": graph.save_version,
        "deleted": {"python_node_ids": [other_node.id]},
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert PythonNode.objects.filter(id=other_node.id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "edge_ends",
    [
        # Both a real id and a temp id for the same end.
        {"start_temp_id": "eeee0000-0000-0000-0000-000000000004", "use_real_start": True},
        # A temp id no node in the request carries.
        {"start_temp_id": "ffff0000-0000-0000-0000-000000000005", "use_real_start": False},
    ],
    ids=["id-and-temp-id", "unknown-temp-id"],
)
def test_edge_with_ambiguous_or_unknown_start_is_rejected(
    auth_client, graph, python_node, start_node, edge_ends
):
    edge = {
        "graph": graph.id,
        "start_temp_id": edge_ends["start_temp_id"],
        "end_node_id": start_node.id,
    }
    if edge_ends["use_real_start"]:
        edge["start_node_id"] = python_node.id
    payload = {"save_version": graph.save_version, "edge_list": [edge]}

    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert not Edge.objects.filter(graph=graph).exists()


# ---------------------------------------------------------------------------
# Optimistic locking — save_flow
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_save_flow_success_increments_save_version(auth_client, graph):
    initial_version = graph.save_version
    payload = {
        "save_version": initial_version,
        "python_node_list": [
            {"graph": graph.id, "python_code": _PYTHON_CODE_DATA},
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["save_version"] == initial_version + 1
    graph.refresh_from_db()
    assert graph.save_version == initial_version + 1


@pytest.mark.django_db
def test_save_flow_stale_version_is_409_and_writes_nothing(auth_client, graph):
    Graph.objects.filter(pk=graph.pk).update(save_version=5)

    payload = {
        "save_version": 1,  # stale
        "python_node_list": [
            {"graph": graph.id, "python_code": _PYTHON_CODE_DATA},
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_409_CONFLICT, response.content
    assert PythonNode.objects.filter(graph=graph).count() == 0
    graph.refresh_from_db()
    assert graph.save_version == 5
