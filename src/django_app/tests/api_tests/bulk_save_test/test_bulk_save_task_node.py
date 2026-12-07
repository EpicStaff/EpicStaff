"""
Integration tests for TaskNode in the graph bulk-save endpoint
(POST /graphs/{id}/save/) and the graph/{id}/ detail response.

Covers:
- Create: with surface_list (stored and returned), with inline_surface payload
- Update: replace surface_list, replace inline_surface content, null clears it
- Delete: node + InlineSurface + content rows removed via deleted.task_node_ids
- Another org's surface is refused through bulk save
- GET /graphs/{id}/ includes task_node_list with its surfaces
"""

import pytest
from django.urls import reverse
from rest_framework import status

from agents.models import InlineSurface, Surface
from tables.models.graph_models import TaskNode
from tests.fixtures import *  # noqa: F401,F403


def _save_url(graph_id: int) -> str:
    return reverse("graphs-save-flow", args=[graph_id])


def _detail_url(graph_id: int) -> str:
    return reverse("graphs-detail", args=[graph_id])


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_create_task_node_with_surface_list(
    auth_client, graph, shared_surface, agent_owned_surface, agent_definition
):
    payload = {
        "save_version": graph.save_version,
        "task_node_list": [
            {
                "graph": graph.id,
                "node_name": "task-with-surfaces",
                "agent_definition": agent_definition.id,
                "surface_list": [shared_surface.id, agent_owned_surface.id],
            },
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    node = TaskNode.objects.get(graph=graph, node_name="task-with-surfaces")
    assert set(node.surface_list.values_list("id", flat=True)) == {
        shared_surface.id,
        agent_owned_surface.id,
    }
    [returned] = response.data["task_node_list"]
    assert returned["id"] == node.id
    assert set(returned["surface_list"]) == {shared_surface.id, agent_owned_surface.id}


@pytest.mark.django_db
def test_create_task_node_with_inline_surface(auth_client, graph, py_tool):
    payload = {
        "save_version": graph.save_version,
        "task_node_list": [
            {
                "graph": graph.id,
                "node_name": "task-inline",
                "inline_surface": {
                    "instructions": "be concise",
                    "python_tools": [{"python_tool": py_tool.id, "mode": "allow"}],
                },
            },
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    node = TaskNode.objects.get(graph=graph, node_name="task-inline")
    inline = InlineSurface.objects.get(task_node=node)
    assert inline.instructions == "be concise"
    assert inline.python_tools.count() == 1


# ---------------------------------------------------------------------------
# Update
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_update_task_node_replaces_surface_list(
    auth_client, graph, task_node, shared_surface
):
    surface_b = Surface.objects.create(
        org=shared_surface.org,
        name="bulk-save-shared-surface-b",
        owner_agent=None,
    )
    task_node.surface_list.add(shared_surface)

    payload = {
        "save_version": graph.save_version,
        "task_node_list": [
            {
                "id": task_node.id,
                "graph": graph.id,
                "node_name": task_node.node_name,
                "surface_list": [surface_b.id],
            },
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    task_node.refresh_from_db()
    assert set(task_node.surface_list.values_list("id", flat=True)) == {surface_b.id}


@pytest.mark.django_db
def test_update_task_node_replaces_inline_surface_content(
    auth_client, graph, task_node, py_tool, mcp_tool
):
    InlineSurface.objects.create(task_node=task_node)

    payload = {
        "save_version": graph.save_version,
        "task_node_list": [
            {
                "id": task_node.id,
                "graph": graph.id,
                "node_name": task_node.node_name,
                "inline_surface": {
                    "python_tools": [],
                    "mcp_tools": [{"mcp_tool": mcp_tool.id, "mode": "allow"}],
                },
            },
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    inline = InlineSurface.objects.get(task_node=task_node)
    assert inline.python_tools.count() == 0
    assert inline.mcp_tools.count() == 1


@pytest.mark.django_db
def test_update_task_node_inline_surface_null_deletes_it(auth_client, graph, task_node):
    InlineSurface.objects.create(task_node=task_node, instructions="drop me")

    payload = {
        "save_version": graph.save_version,
        "task_node_list": [
            {
                "id": task_node.id,
                "graph": graph.id,
                "node_name": task_node.node_name,
                "inline_surface": None,
            },
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert not InlineSurface.objects.filter(task_node=task_node).exists()


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_delete_task_node_removes_inline_surface_and_content(
    auth_client, graph, task_node, py_tool
):
    inline = InlineSurface.objects.create(task_node=task_node)
    inline.python_tools.create(python_tool=py_tool, mode="allow")

    payload = {
        "save_version": graph.save_version,
        "deleted": {"task_node_ids": [task_node.id]},
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert not TaskNode.objects.filter(id=task_node.id).exists()
    assert not InlineSurface.objects.filter(id=inline.id).exists()


# ---------------------------------------------------------------------------
# Validation through bulk save
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_create_task_node_rejects_cross_org_surface(
    auth_client, graph, other_org_surface
):
    """`surface_list` is an org-scoped pk field, so another org's surface is
    rejected as an ordinary field error (exactly like a non-existent pk) and
    lands under errors.task_node_list, before TaskNodeSerializer.validate()
    ever sees it."""
    payload = {
        "save_version": graph.save_version,
        "task_node_list": [
            {
                "graph": graph.id,
                "node_name": "task-cross-org",
                "surface_list": [other_org_surface.id],
            },
        ],
    }
    response = auth_client.post(_save_url(graph.id), payload, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    [node_error] = response.data["errors"]["task_node_list"]
    assert node_error["index"] == 0
    assert "surface_list" in node_error["errors"]
    assert not TaskNode.objects.filter(graph=graph, node_name="task-cross-org").exists()


# ---------------------------------------------------------------------------
# GET /graphs/{id}/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_get_graph_detail_returns_task_node_list(
    auth_client, graph, task_node, shared_surface
):
    task_node.surface_list.add(shared_surface)
    InlineSurface.objects.create(task_node=task_node, instructions="hello")

    response = auth_client.get(_detail_url(graph.id))

    assert response.status_code == status.HTTP_200_OK, response.content
    task_nodes = response.data["task_node_list"]
    assert len(task_nodes) == 1
    assert task_nodes[0]["surface_list"] == [shared_surface.id]
    assert task_nodes[0]["inline_surface"]["instructions"] == "hello"
