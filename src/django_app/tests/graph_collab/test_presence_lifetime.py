"""
Presence lives in Redis under a time limit that each open socket keeps renewing, and each
renewal sends the socket's own client the current editors. So what is shown follows the
sockets that really exist: the editors of a killed worker disappear, an open socket stays
listed for as long as it is open, a client whose list went wrong is put right, and an
unreachable Redis closes no socket and keeps no closed one in the graph's event group.
"""

import asyncio

import pytest
from asgiref.sync import sync_to_async
from channels.layers import get_channel_layer

from tables.graph_collab.presence_service import GraphPresenceService, PresenceSocket

ENTRY_TTL_SECONDS = 100
# Below the limit on its own, past it when done twice.
MOST_OF_THE_TTL_SECONDS = 75
HEARTBEAT_SECONDS = 0.05


class FakeClock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def make_heartbeating_worker(make_worker, clock):
    def _make():
        return make_worker(
            presence_service=GraphPresenceService(ENTRY_TTL_SECONDS, clock),
            presence_heartbeat_interval=HEARTBEAT_SECONDS,
        )

    return _make


async def _next_editors_shown(socket) -> list[int]:
    while True:
        message = await socket.receive_json_from()
        if message["type"] == "presence_state":
            return sorted(editor["user_id"] for editor in message["editors"])


async def _connect(worker, graph_id, user) -> tuple:
    """Open a socket on `worker`; returns it and the ids of the editors it was shown."""
    socket = worker(graph_id, user)
    connected, _ = await socket.connect()
    assert connected
    return socket, await _next_editors_shown(socket)


async def _editors_shown_by_a_new_heartbeat(socket) -> list[int]:
    while not await socket.receive_nothing(timeout=0):
        await socket.receive_json_from()
    # A heartbeat may have been halfway when this was called; the one after it was not.
    await _next_editors_shown(socket)
    return await _next_editors_shown(socket)


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_editor_of_a_killed_worker_expires_while_an_open_socket_stays_listed(
    test_graph, test_user, second_user, superadmin, make_heartbeating_worker, clock
):
    # A killed worker runs no disconnect: all it leaves behind is the entry in Redis.
    await sync_to_async(GraphPresenceService(ENTRY_TTL_SECONDS, clock).mark_present)(
        PresenceSocket(
            graph_id=test_graph.pk,
            user_id=second_user.pk,
            channel_name="killed-worker-channel",
            joined_at=1.0,
        )
    )
    editor, _ = await _connect(make_heartbeating_worker(), test_graph.pk, test_user)

    clock.now += MOST_OF_THE_TTL_SECONDS
    before_expiry = await _editors_shown_by_a_new_heartbeat(editor)
    clock.now += MOST_OF_THE_TTL_SECONDS
    after_expiry = await _editors_shown_by_a_new_heartbeat(editor)
    newcomer, shown_to_newcomer = await _connect(
        make_heartbeating_worker(), test_graph.pk, superadmin
    )

    await newcomer.disconnect()
    await editor.disconnect()

    assert before_expiry == sorted([test_user.pk, second_user.pk])
    assert after_expiry == [test_user.pk]
    assert shown_to_newcomer == sorted([test_user.pk, superadmin.pk])


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_editor_wrongly_told_that_a_present_user_left_is_put_right_by_the_next_heartbeat(
    test_graph, test_user, second_user, make_heartbeating_worker
):
    worker = make_heartbeating_worker()
    editor, _ = await _connect(worker, test_graph.pk, test_user)
    other_editor, _ = await _connect(worker, test_graph.pk, second_user)

    await get_channel_layer().group_send(
        f"graph_edit_{test_graph.pk}", {"type": "user_left", "user_id": second_user.pk}
    )
    while (await editor.receive_json_from())["type"] != "user_left":
        pass
    shown = await _editors_shown_by_a_new_heartbeat(editor)

    await other_editor.disconnect()
    await editor.disconnect()

    assert shown == sorted([test_user.pk, second_user.pk])


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_open_socket_survives_a_redis_restart_and_is_listed_again(
    test_graph,
    test_user,
    second_user,
    make_heartbeating_worker,
    presence_redis,
    presence_redis_server,
):
    editor, _ = await _connect(make_heartbeating_worker(), test_graph.pk, test_user)

    presence_redis_server.connected = False
    await asyncio.sleep(HEARTBEAT_SECONDS * 5)
    presence_redis_server.connected = True
    presence_redis.flushall()
    shown_after_restart = await _editors_shown_by_a_new_heartbeat(editor)
    newcomer, shown_to_newcomer = await _connect(
        make_heartbeating_worker(), test_graph.pk, second_user
    )

    await newcomer.disconnect()
    await editor.disconnect()

    assert shown_after_restart == [test_user.pk]
    assert shown_to_newcomer == sorted([test_user.pk, second_user.pk])


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_socket_closed_while_redis_is_unreachable_leaves_the_event_group(
    test_graph, test_user, make_communicator, presence_redis_server
):
    editor, _ = await _connect(make_communicator, test_graph.pk, test_user)
    group = f"graph_edit_{test_graph.pk}"
    channel_layer = get_channel_layer()
    assert len(channel_layer.groups[group]) == 1

    presence_redis_server.connected = False
    await editor.disconnect()

    assert not channel_layer.groups.get(group)
