"""
The ws ticket is the only credential of the graph co-editing websocket: a missing, unknown,
reused or corrupted ticket, or one whose user was deleted or deactivated, authenticates
nobody. Redis is fakeredis so the real set/getdel logic runs.
"""

import pytest
from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model

from rbac.identity.tickets import sse_ticket_service, ws_ticket_service
from tables.graph_collab.ws_auth import TicketAuthMiddleware
from tests.graph_collab.conftest import application


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("ticket_state", ["missing", "unknown", "already_used"])
async def test_ws_connect_without_a_valid_ticket_is_rejected(
    fake_redis, test_graph, test_user, ticket_state
):
    query = ""
    if ticket_state == "unknown":
        query = "?ticket=completely-unknown-token"
    elif ticket_state == "already_used":
        ticket, _ = await sync_to_async(ws_ticket_service.issue)(test_user)
        await sync_to_async(ws_ticket_service.consume)(ticket)
        query = f"?ticket={ticket}"

    communicator = WebsocketCommunicator(
        TicketAuthMiddleware(application), f"ws/graphs/{test_graph.pk}/edit/{query}"
    )
    connected, code = await communicator.connect()

    assert (connected, code) == (False, 4401)


@pytest.mark.django_db
@pytest.mark.parametrize("value", [b"not-an-int", b"7:", b"7:x", b":3", b"7:3:1"])
def test_consume_corrupted_stored_value_returns_none(fake_redis, value):
    fake_redis.set(ws_ticket_service._key("bad"), value)

    assert ws_ticket_service.consume("bad") is None


@pytest.mark.django_db
def test_consume_deleted_user_returns_none(fake_redis):
    user = get_user_model().objects.create_user(email="ticket4@example.com", password="Pass123!")
    token, _ = ws_ticket_service.issue(user)
    user.delete()

    assert ws_ticket_service.consume(token) is None


@pytest.mark.django_db
@pytest.mark.parametrize("service", [ws_ticket_service, sse_ticket_service], ids=["ws", "sse"])
def test_consume_refuses_user_deactivated_after_issue(fake_redis, service):
    user = get_user_model().objects.create_user(
        email="ticket-inactive@example.com", password="Pass123!"
    )
    token, _ = service.issue(user)

    user.is_active = False
    user.save(update_fields=["is_active"])

    assert service.consume(token) is None
    assert fake_redis.get(service._key(token)) is None
