"""
Integration tests: every graph mutation path broadcasts graph_saved to the graph's edit
group, a refused save broadcasts nothing, and a broken channel layer never fails a save.
"""

import asyncio
from unittest.mock import AsyncMock

import pytest
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.urls import reverse
from rest_framework import status

from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph
from tests.fixtures import *  # noqa: F401,F403


def _subscribe_to_graph(channel_layer, graph_id: int) -> str:
    """Add a fresh channel to the graph group and return the channel name."""
    channel_name = async_to_sync(channel_layer.new_channel)()
    async_to_sync(channel_layer.group_add)(f"graph_edit_{graph_id}", channel_name)
    return channel_name


async def _receive_or_none(channel_layer, channel_name: str):
    try:
        return await asyncio.wait_for(channel_layer.receive(channel_name), timeout=0.2)
    except asyncio.TimeoutError:
        return None


def _assert_graph_saved(channel_layer, channel_name: str, graph_id: int, user_id: int) -> None:
    message = async_to_sync(_receive_or_none)(channel_layer, channel_name)
    assert message is not None, "no graph_saved broadcast"
    assert message["type"] == "graph_saved"
    assert message["graph_id"] == graph_id
    assert message["saved_by"]["user_id"] == user_id
    assert message["new_save_version"] == Graph.objects.get(pk=graph_id).save_version


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["put", "patch"])
def test_update_broadcasts_graph_saved(auth_client, regular_user, graph, method):
    channel_layer = get_channel_layer()
    channel_name = _subscribe_to_graph(channel_layer, graph.id)

    response = getattr(auth_client, method)(
        reverse("graphs-detail", args=[graph.id]),
        {"name": "renamed graph", "save_version": graph.save_version},
        format="json",
    )
    assert response.status_code == status.HTTP_200_OK, response.content

    _assert_graph_saved(channel_layer, channel_name, graph.id, regular_user.pk)


@pytest.mark.django_db
def test_save_flow_broadcasts_graph_saved(auth_client, regular_user, graph):
    channel_layer = get_channel_layer()
    channel_name = _subscribe_to_graph(channel_layer, graph.id)

    payload = {
        "save_version": graph.save_version,
        "python_node_list": [
            {
                "graph": graph.id,
                "python_code": {
                    "code": "def main(): return 1",
                    "entrypoint": "main",
                    "libraries": [],
                },
            }
        ],
    }
    response = auth_client.post(
        reverse("graphs-save-flow", args=[graph.id]), payload, format="json"
    )
    assert response.status_code == status.HTTP_200_OK, response.content

    _assert_graph_saved(channel_layer, channel_name, graph.id, regular_user.pk)


@pytest.mark.django_db
def test_restore_broadcasts_graph_saved(auth_client, regular_user, graph):
    version = GraphVersioningService().save_version(graph, name="v1")

    channel_layer = get_channel_layer()
    channel_name = _subscribe_to_graph(channel_layer, graph.id)

    response = auth_client.post(
        reverse("graph-versions-restore", args=[version.id]),
        {"save_version": graph.save_version},
        format="json",
    )
    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["graph_id"] == graph.id

    _assert_graph_saved(channel_layer, channel_name, graph.id, regular_user.pk)


@pytest.mark.django_db
def test_save_flow_version_conflict_does_not_broadcast(auth_client, graph):
    channel_layer = get_channel_layer()
    channel_name = _subscribe_to_graph(channel_layer, graph.id)

    response = auth_client.post(
        reverse("graphs-save-flow", args=[graph.id]),
        {"save_version": graph.save_version + 999},
        format="json",
    )
    assert response.status_code == status.HTTP_409_CONFLICT, response.content

    assert async_to_sync(_receive_or_none)(channel_layer, channel_name) is None


@pytest.mark.django_db
@pytest.mark.parametrize("layer_state", ["missing", "failing"])
def test_save_succeeds_when_the_broadcast_cannot_be_sent(auth_client, graph, mocker, layer_state):
    layer = None
    if layer_state == "failing":
        layer = mocker.MagicMock()
        layer.group_send = AsyncMock(side_effect=ConnectionError("channel layer down"))
    mocker.patch("tables.graph_collab.notifications.get_channel_layer", return_value=layer)

    response = auth_client.patch(
        reverse("graphs-detail", args=[graph.id]),
        {"name": "saved anyway", "save_version": graph.save_version},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert Graph.objects.get(pk=graph.id).name == "saved anyway"
