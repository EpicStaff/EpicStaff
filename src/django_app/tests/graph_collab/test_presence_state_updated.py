"""
A profile change refreshes the editor's presence card in every graph they are editing:
the stored presence is updated and each graph's edit group gets presence_state_updated,
which the consumer forwards to its client.
"""

import asyncio

import pytest
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.urls import reverse
from rest_framework import status

from tables.graph_collab.presence_service import presence_service
from tests.graph_collab.conftest import _editor


async def _receive_or_none(channel_layer, channel_name: str):
    try:
        return await asyncio.wait_for(channel_layer.receive(channel_name), timeout=0.2)
    except asyncio.TimeoutError:
        return None


@pytest.mark.django_db
def test_profile_rename_refreshes_presence_in_every_graph_the_user_edits(
    auth_client, regular_user
):
    channel_layer = get_channel_layer()
    channels = {}
    for graph_id in (10, 20, 30):
        channels[graph_id] = async_to_sync(channel_layer.new_channel)()
        async_to_sync(channel_layer.group_add)(f"graph_edit_{graph_id}", channels[graph_id])
    presence_service.add(graph_id=10, channel_name="ch-a", editor=_editor(regular_user.pk, "Old"))
    presence_service.add(graph_id=20, channel_name="ch-b", editor=_editor(regular_user.pk, "Old"))
    presence_service.add(graph_id=20, channel_name="ch-c", editor=_editor(99999, "Other"))
    presence_service.add(graph_id=30, channel_name="ch-d", editor=_editor(99999, "Other"))

    response = auth_client.patch(reverse("profile"), {"display_name": "New Name"}, format="json")
    assert response.status_code == status.HTTP_200_OK

    for graph_id in (10, 20):
        message = async_to_sync(_receive_or_none)(channel_layer, channels[graph_id])
        assert message is not None, f"no broadcast to graph {graph_id}"
        assert message["type"] == "presence_state_updated"
        assert message["editor"]["user_id"] == regular_user.pk
        assert message["editor"]["display_name"] == "New Name"
    assert async_to_sync(_receive_or_none)(channel_layer, channels[30]) is None
    assert sorted(e.display_name for e in presence_service.get_editors(20)) == [
        "New Name",
        "Other",
    ]


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_presence_state_updated_handler_forwards_event_to_client(
    test_graph, test_user, make_communicator
):
    communicator = make_communicator(test_graph.pk, test_user)
    await communicator.connect()
    await communicator.receive_json_from()  # presence_state
    await communicator.receive_json_from()  # user_joined (self)

    await get_channel_layer().group_send(
        f"graph_edit_{test_graph.pk}",
        {
            "type": "presence_state_updated",
            "editor": {"user_id": test_user.pk, "display_name": "Updated", "avatar_url": None},
        },
    )

    msg = await communicator.receive_json_from()
    assert msg["type"] == "presence_state_updated"
    assert msg["editor"]["user_id"] == test_user.pk
    assert msg["editor"]["display_name"] == "Updated"

    await communicator.disconnect()
