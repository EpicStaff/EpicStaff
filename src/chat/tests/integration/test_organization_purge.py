from datetime import date, timedelta

import pytest
from application.orchestrators.retention import RetentionOrchestrator
from common.utils import new_id, utcnow
from domain.enums import BindingStyle, Role, RunState, Stream
from domain.models import CallbackReceipt, ConversationEvent, Message, VisitorToken
from sqlalchemy import text
from tests.errors import first_error
from tests.factories import make_binding, make_closed, make_conversation

ORGANIZATIONS = "/chat/internal/v1/organizations"
KEY_HEADER = "X-Internal-Api-Key"
DELETED_ORG, KEPT_ORG = 1, 2

# Every chat table, with the rows of one org: each reaches the org through its own column, its
# binding or its conversation. A table missing here would be one the purge is never checked on.
_ORG_ROWS = {
    "binding": "SELECT count(*) FROM binding WHERE org_id = :org_id",
    "conversation": "SELECT count(*) FROM conversation c JOIN binding b ON b.id = c.binding_id WHERE b.org_id = :org_id",
    "message": "SELECT count(*) FROM message m JOIN conversation c ON c.id = m.conversation_id JOIN binding b ON b.id = c.binding_id WHERE b.org_id = :org_id",
    "conversation_event": "SELECT count(*) FROM conversation_event WHERE org_id = :org_id",
    "visitor_token": "SELECT count(*) FROM visitor_token t JOIN conversation c ON c.id = t.conversation_id JOIN binding b ON b.id = c.binding_id WHERE b.org_id = :org_id",
    "callback_receipt": "SELECT count(*) FROM callback_receipt r JOIN conversation c ON c.id = r.conversation_id JOIN binding b ON b.id = c.binding_id WHERE b.org_id = :org_id",
    "visitor_number_counter": "SELECT count(*) FROM visitor_number_counter n JOIN binding b ON b.id = n.binding_id WHERE b.org_id = :org_id",
    "operator_alias": "SELECT count(*) FROM operator_alias a JOIN binding b ON b.id = a.binding_id WHERE b.org_id = :org_id",
    "daily_usage": "SELECT count(*) FROM daily_usage u JOIN binding b ON b.id = u.binding_id WHERE b.org_id = :org_id",
    "operator_profile": "SELECT count(*) FROM operator_profile WHERE org_id = :org_id",
}
EVERY_TABLE_ONCE = {table: 1 for table in _ORG_ROWS}
NOTHING = {table: 0 for table in _ORG_ROWS}


@pytest.fixture
def key_headers(settings):
    return {KEY_HEADER: settings.CHAT_INTERNAL_API_KEY}


async def _store_org(uow_factory, org_id: int, **conversation_state):
    """One desk of the org with one conversation, and one row in every table the org owns."""
    now = utcnow()
    binding = make_binding(org_id=org_id, style=BindingStyle.ONGOING)
    conversation = make_conversation(binding, mode="human", **conversation_state)
    async with uow_factory() as uow:
        await uow.bindings.add(binding)
        await uow.conversations.add(conversation)
        message = Message(id=new_id(), conversation_id=conversation.id, role=Role.USER, content="my phone number is ...", actions=None, session_id=None, created_at=now, author_user_id=None)
        await uow.messages.add(message)
        await uow.events.add(ConversationEvent(id=new_id(), stream=Stream.CONVERSATION, conversation_id=conversation.id, org_id=org_id, type="message.created", payload={}, created_at=now))
        await uow.visitor_tokens.add(VisitorToken(new_id().hex * 2, conversation.id, now, now))
        # Still owed: an org purge deletes it anyway, the org's sessions are gone with the org.
        await uow.receipts.add(CallbackReceipt(run_id=conversation_state.get("active_run_id") or new_id(), conversation_id=conversation.id, message_id=message.id, secret="s" * 32, created_at=now))
        await uow.visitor_numbers.next(binding.id)
        await uow.operator_aliases.set(binding.id, 7, "Anna", now)
        await uow.usage.add_daily(binding.id, date(2026, 1, 1), 100)
        await uow.operator_profiles.remember(org_id, 7, "Anna Smith", now)
        await uow.commit()
    return binding


async def _org_rows(session_factory, org_id: int) -> dict[str, int]:
    async with session_factory() as session:
        return {table: (await session.execute(text(query), {"org_id": org_id})).scalar_one() for table, query in _ORG_ROWS.items()}


async def test_purge_deletes_every_row_of_the_org_and_none_of_another(client, uow_factory, session_factory, key_headers):
    # A run in progress keeps a conversation from the time-based purge, but not from this one.
    await _store_org(uow_factory, DELETED_ORG, run_state=RunState.RUNNING, active_run_id=new_id(), active_since=utcnow())
    await _store_org(uow_factory, KEPT_ORG)
    assert await _org_rows(session_factory, DELETED_ORG) == EVERY_TABLE_ONCE

    response = await client.delete(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)

    assert response.status_code == 200
    assert response.json() == {"deleted": 1}
    assert await _org_rows(session_factory, DELETED_ORG) == NOTHING
    assert await _org_rows(session_factory, KEPT_ORG) == EVERY_TABLE_ONCE


async def test_purge_of_an_org_with_no_data_deletes_nothing(client, uow_factory, session_factory, key_headers):
    await _store_org(uow_factory, KEPT_ORG)

    first = await client.delete(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)

    assert (first.status_code, first.json()) == (200, {"deleted": 0})
    assert await _org_rows(session_factory, KEPT_ORG) == EVERY_TABLE_ONCE


async def test_purge_deletes_the_conversations_of_every_batch_and_every_desk(uow_factory, session_factory):
    desks = [make_binding(org_id=DELETED_ORG), make_binding(org_id=DELETED_ORG)]
    async with uow_factory() as uow:
        for desk in desks:
            await uow.bindings.add(desk)
            for _ in range(3):
                await uow.conversations.add(make_closed(desk, closed_at=utcnow() - timedelta(days=1)))
        await uow.commit()

    deleted = await RetentionOrchestrator(uow_factory, batch_size=2).purge_organization(DELETED_ORG)

    assert deleted == 6
    assert await _org_rows(session_factory, DELETED_ORG) == NOTHING


async def test_count_names_the_conversations_a_purge_would_delete_and_none_of_another_org(client, uow_factory, key_headers):
    # Open, running and closed alike, on every desk of the org.
    await _store_org(uow_factory, DELETED_ORG, run_state=RunState.RUNNING, active_run_id=new_id(), active_since=utcnow())
    desk = await _store_org(uow_factory, DELETED_ORG)
    async with uow_factory() as uow:
        await uow.conversations.add(make_closed(desk, closed_at=utcnow() - timedelta(days=1)))
        await uow.commit()
    await _store_org(uow_factory, KEPT_ORG)

    counted = await client.get(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)
    purged = await client.delete(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)

    assert (counted.status_code, counted.json()) == (200, {"conversations": 3})
    assert purged.json() == {"deleted": 3}


async def test_count_of_an_org_with_no_data_is_zero(client, uow_factory, key_headers):
    await _store_org(uow_factory, KEPT_ORG)

    response = await client.get(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)

    assert (response.status_code, response.json()) == (200, {"conversations": 0})


async def test_a_purged_org_counts_no_conversations(client, uow_factory, key_headers):
    await _store_org(uow_factory, DELETED_ORG)
    await _store_org(uow_factory, KEPT_ORG)

    await client.delete(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)

    assert (await client.get(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)).json() == {"conversations": 0}
    assert (await client.get(f"{ORGANIZATIONS}/{KEPT_ORG}", headers=key_headers)).json() == {"conversations": 1}


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="missing"),
        pytest.param({KEY_HEADER: "wrong-key"}, id="wrong"),
        pytest.param({KEY_HEADER: ""}, id="empty"),
    ],
)
@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_organization_routes_reject_a_missing_or_wrong_key(client, uow_factory, session_factory, headers, method):
    await _store_org(uow_factory, DELETED_ORG)

    response = await client.request(method, f"{ORGANIZATIONS}/{DELETED_ORG}", headers=headers)

    assert response.status_code == 401
    assert first_error(response)["code"] == "invalid_internal_key"
    assert await _org_rows(session_factory, DELETED_ORG) == EVERY_TABLE_ONCE


@pytest.mark.parametrize("method", ["GET", "DELETE"])
@pytest.mark.parametrize("org_id", ["0", "-1", str(2**31)])
async def test_organization_routes_reject_an_org_id_outside_the_integer_column(client, uow_factory, session_factory, key_headers, org_id, method):
    await _store_org(uow_factory, DELETED_ORG)

    response = await client.request(method, f"{ORGANIZATIONS}/{org_id}", headers=key_headers)

    assert response.status_code == 400
    assert first_error(response)["code"] == "validation_error"
    assert await _org_rows(session_factory, DELETED_ORG) == EVERY_TABLE_ONCE


async def test_purge_accepts_the_largest_org_id(client, key_headers):
    response = await client.delete(f"{ORGANIZATIONS}/{2**31 - 1}", headers=key_headers)

    assert (response.status_code, response.json()) == (200, {"deleted": 0})
