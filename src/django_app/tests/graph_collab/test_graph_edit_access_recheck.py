"""An open graph co-editing socket keeps checking that its user may still read the graph.

Access is checked when the socket opens, but a user can lose it while connected: removed from
the organisation, deactivated or deleted, or left with a role that no longer reads flows. The
server repeats the opening check every `access_recheck_interval` seconds, also while no event
flows, and closes the socket with the code `connect()` would use for the same state (4404,
4401, 4403). From then on the socket gets no event, and the other editors see the user leave
exactly as on a normal disconnect. A user who keeps access stays connected. A re-check that
cannot run closes the socket as a server error (1011) rather than leaving it open unchecked.
"""

import threading
import time

import pytest
from asgiref.sync import sync_to_async
from channels.layers import get_channel_layer
from django.contrib.auth import get_user_model
from django.db import OperationalError

from rbac.models import OrganizationUser, RolePermission
from rbac.models.enums import Permission, ResourceType
from tables.graph_collab import consumers
from tables.graph_collab.consumers import GraphEditConsumer

RECHECK_SECONDS = 0.2
# Ten re-check intervals: generous for a slow machine, still far below the default interval.
CLOSE_DEADLINE_SECONDS = 2.0


@pytest.fixture(autouse=True)
def short_access_recheck_interval(monkeypatch):
    monkeypatch.setattr(GraphEditConsumer, "access_recheck_interval", RECHECK_SECONDS)


async def _connected_editor(make_communicator, graph_id, user):
    editor = make_communicator(graph_id, user)
    connected, _ = await editor.connect()
    assert connected
    await editor.receive_json_from()  # presence_state
    await editor.receive_json_from()  # user_joined (self)
    return editor


async def _close_code_within(editor, seconds) -> int | None:
    """The code the server closes `editor` with within `seconds`, or None if it stays open."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if await editor.receive_nothing(timeout=0.05, interval=0.01):
            continue
        output = await editor.receive_output()
        if output["type"] == "websocket.close":
            return output.get("code")
    return None


async def _drain_json(editor) -> list[dict]:
    messages = []
    while not await editor.receive_nothing(timeout=0.3):
        messages.append(await editor.receive_json_from())
    return messages


def _graph_modified(graph_id) -> dict:
    return {"type": "graph_modified", "graph_id": graph_id, "changes": {"nodes": [1]}}


async def _broadcast_to_graph_editors(graph_id, event):
    await get_channel_layer().group_send(f"graph_edit_{graph_id}", event)


def _remove_membership(user):
    OrganizationUser.objects.filter(user=user).delete()


def _deactivate(user):
    get_user_model().objects.filter(pk=user.pk).update(is_active=False)


def _delete(user):
    get_user_model().objects.filter(pk=user.pk).delete()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_removed_member_is_closed_like_a_missing_graph_and_gets_no_later_event(
    test_graph, test_user, make_communicator
):
    editor = await _connected_editor(make_communicator, test_graph.pk, test_user)

    await sync_to_async(_remove_membership)(test_user)
    close_code = await _close_code_within(editor, CLOSE_DEADLINE_SECONDS)
    await _broadcast_to_graph_editors(test_graph.pk, _graph_modified(test_graph.pk))
    nothing_after_close = await editor.receive_nothing()
    await editor.disconnect()

    assert close_code == 4404
    assert nothing_after_close


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "queued_event",
    [
        {"type": "user_left", "user_id": 999},
        {"type": "user_joined", "editor": {"user_id": 999}},
        {"type": "graph_modified", "graph_id": 1, "changes": {}},
        {"type": "graph_saved", "graph_id": 1},
        {"type": "presence_state", "editors": []},
        {"type": "presence_state_updated", "editors": []},
    ],
    ids=lambda event: event["type"],
)
async def test_event_already_queued_for_a_socket_closed_for_lost_access_is_dropped(
    test_graph, test_user, make_communicator, queued_event
):
    # Another editor's `user_left`, sent while several sockets lose access in the same
    # re-check round, can reach this socket's channel after the server closed it. An ASGI
    # server rejects any frame after the close, so the event must be dropped, not sent.
    editor = await _connected_editor(make_communicator, test_graph.pk, test_user)
    channel_layer = get_channel_layer()
    [editor_channel] = channel_layer.groups[f"graph_edit_{test_graph.pk}"]

    await sync_to_async(_remove_membership)(test_user)
    close_code = await _close_code_within(editor, CLOSE_DEADLINE_SECONDS)
    await channel_layer.send(editor_channel, queued_event)
    frames_after_close = []
    while not await editor.receive_nothing():
        frames_after_close.append(await editor.receive_output())
    await editor.disconnect()

    assert close_code == 4404
    assert frames_after_close == []


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("lose_account", [_deactivate, _delete], ids=["deactivated", "deleted"])
async def test_user_whose_account_is_gone_is_closed_as_unauthenticated(
    test_graph, test_user, make_communicator, lose_account
):
    editor = await _connected_editor(make_communicator, test_graph.pk, test_user)

    await sync_to_async(lose_account)(test_user)
    close_code = await _close_code_within(editor, CLOSE_DEADLINE_SECONDS)
    await editor.disconnect()

    assert close_code == 4401


@pytest.fixture
def flows_reader(default_org, custom_role_user):
    return custom_role_user(
        default_org, "collab-flows-reader@example.com", {ResourceType.FLOWS: Permission.READ}
    )


def _revoke_flows_read(user):
    role = OrganizationUser.objects.get(user=user).role
    RolePermission.objects.filter(role=role, resource_type=ResourceType.FLOWS.value).delete()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_member_whose_role_loses_flows_read_is_closed_as_forbidden(
    test_graph, flows_reader, make_communicator
):
    editor = await _connected_editor(make_communicator, test_graph.pk, flows_reader)

    await sync_to_async(_revoke_flows_read)(flows_reader)
    close_code = await _close_code_within(editor, CLOSE_DEADLINE_SECONDS)
    await editor.disconnect()

    assert close_code == 4403


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_user_who_keeps_access_stays_connected_across_rechecks(
    test_graph, test_user, make_communicator
):
    editor = await _connected_editor(make_communicator, test_graph.pk, test_user)

    stayed_silent = await editor.receive_nothing(timeout=RECHECK_SECONDS * 4)
    event = _graph_modified(test_graph.pk)
    await _broadcast_to_graph_editors(test_graph.pk, event)
    received = await editor.receive_json_from()
    await editor.disconnect()

    assert stayed_silent
    assert received == event


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_socket_is_closed_as_a_server_error_when_the_recheck_cannot_run(
    test_graph, test_user, make_communicator, monkeypatch
):
    def database_unreachable(user_id):
        raise OperationalError("could not connect to server")

    monkeypatch.setattr(consumers, "reload_active_user", database_unreachable)
    editor = await _connected_editor(make_communicator, test_graph.pk, test_user)

    close_code = await _close_code_within(editor, CLOSE_DEADLINE_SECONDS)
    await editor.disconnect()

    assert close_code == 1011


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_other_editors_see_a_user_closed_for_lost_access_leave(
    test_graph, test_user, second_user, make_communicator
):
    observer = await _connected_editor(make_communicator, test_graph.pk, test_user)
    leaver = await _connected_editor(make_communicator, test_graph.pk, second_user)
    await observer.receive_json_from()  # user_joined (leaver)

    await sync_to_async(_remove_membership)(second_user)
    close_code = await _close_code_within(leaver, CLOSE_DEADLINE_SECONDS)
    # What the ASGI server does once the close handshake is over.
    await leaver.disconnect()
    observer_messages = await _drain_json(observer)
    await observer.disconnect()

    assert close_code == 4404
    assert [message for message in observer_messages if message["type"] == "user_left"] == [
        {"type": "user_left", "user_id": second_user.pk}
    ]


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_user_closed_for_lost_access_leaves_even_when_the_channel_layer_fails_to_drop_them(
    test_graph, test_user, second_user, make_communicator, monkeypatch
):
    observer = await _connected_editor(make_communicator, test_graph.pk, test_user)
    leaver = await _connected_editor(make_communicator, test_graph.pk, second_user)
    await observer.receive_json_from()  # user_joined (leaver)

    channel_layer = get_channel_layer()
    working_group_discard = channel_layer.group_discard
    failed_discards = []

    async def group_discard_failing_once(group, channel):
        if not failed_discards:
            failed_discards.append(channel)
            raise ConnectionError("channel layer unreachable")
        await working_group_discard(group, channel)

    monkeypatch.setattr(channel_layer, "group_discard", group_discard_failing_once)

    await sync_to_async(_remove_membership)(second_user)
    close_code = await _close_code_within(leaver, CLOSE_DEADLINE_SECONDS)
    await leaver.disconnect()
    observer_messages = await _drain_json(observer)
    # A new socket is told which editors the server still counts as present.
    newcomer = make_communicator(test_graph.pk, test_user)
    newcomer_connected, _ = await newcomer.connect()
    presence_state = await newcomer.receive_json_from()
    await newcomer.disconnect()
    await observer.disconnect()

    assert len(failed_discards) == 1
    assert close_code == 4404
    assert [message for message in observer_messages if message["type"] == "user_left"] == [
        {"type": "user_left", "user_id": second_user.pk}
    ]
    assert newcomer_connected
    assert [editor["user_id"] for editor in presence_state["editors"]] == [test_user.pk]


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("redis_state", ["unreachable", "hanging"])
async def test_user_who_lost_access_is_closed_even_when_presence_cannot_be_left(
    test_graph,
    test_user,
    make_communicator,
    monkeypatch,
    presence_redis,
    presence_redis_server,
    redis_state,
):
    monkeypatch.setattr(consumers, "LEAVE_WAIT_BEFORE_CLOSE_SECONDS", RECHECK_SECONDS)
    editor = await _connected_editor(make_communicator, test_graph.pk, test_user)
    redis_answers = threading.Event()
    working_pipeline = presence_redis.pipeline

    def pipeline_once_redis_answers(*args, **kwargs):
        redis_answers.wait(timeout=CLOSE_DEADLINE_SECONDS * 5)
        return working_pipeline(*args, **kwargs)

    if redis_state == "unreachable":
        presence_redis_server.connected = False
    else:
        monkeypatch.setattr(presence_redis, "pipeline", pipeline_once_redis_answers)

    await sync_to_async(_remove_membership)(test_user)
    close_code = await _close_code_within(editor, CLOSE_DEADLINE_SECONDS)
    redis_answers.set()
    await editor.disconnect()

    assert close_code == 4404
