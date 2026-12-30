import asyncio
import contextlib
from datetime import date, timedelta

import httpx
import pytest
from application.orchestrators import retention
from application.orchestrators.retention import RetentionOrchestrator
from common.utils import new_id, utcnow
from domain.enums import BindingStyle, Role, RunState, Stream
from domain.models import CallbackReceipt, ConversationEvent, Message, VisitorToken
from loguru import logger
from sqlalchemy import text
from tests.errors import first_error
from tests.factories import make_binding, make_closed, make_conversation
from tests.telegram_api import BOT_TOKEN, OTHER_BOT_TOKEN, FakeTelegram, add_telegram_desk, telegram_app, telegram_connector, telegram_error, telegram_ok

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


async def test_purge_deletes_the_conversations_of_every_batch_and_every_desk(settings, uow_factory, session_factory, django):
    desks = [make_binding(org_id=DELETED_ORG), make_binding(org_id=DELETED_ORG)]
    async with uow_factory() as uow:
        for desk in desks:
            await uow.bindings.add(desk)
            for _ in range(3):
                await uow.conversations.add(make_closed(desk, closed_at=utcnow() - timedelta(days=1)))
        await uow.commit()

    async with telegram_connector(settings, uow_factory, django, FakeTelegram()) as telegram:
        deleted = await RetentionOrchestrator(uow_factory, telegram=telegram, batch_size=2).purge_organization(DELETED_ORG)

    assert deleted == 6
    assert await _org_rows(session_factory, DELETED_ORG) == NOTHING


# ---- desks connected to Telegram ------------------------------------------------------------------

OTHER_HOOK = "https://other.example.com/hook"


async def _add_closed_conversations(uow_factory, binding, count: int) -> None:
    async with uow_factory() as uow:
        for _ in range(count):
            await uow.conversations.add(make_closed(binding, closed_at=utcnow() - timedelta(days=1)))
        await uow.commit()


async def _telegram_org(client, uow_factory, django, telegram):
    """Org DELETED_ORG with two desks, each connected to its own bot and holding two conversations."""
    desks = []
    for token in (BOT_TOKEN, OTHER_BOT_TOKEN):
        binding, _ = await add_telegram_desk(client, uow_factory, django, telegram, token, org_id=DELETED_ORG)
        await _add_closed_conversations(uow_factory, binding, 2)
        desks.append(binding)
    telegram.requests.clear()
    return desks


async def test_purge_removes_the_webhook_of_each_telegram_desk_only_when_it_is_still_the_desks(settings, session_factory, uow_factory, django, redis_client, key_headers):
    telegram = FakeTelegram()
    async with telegram_app(settings, django, redis_client, telegram) as client:
        await _telegram_org(client, uow_factory, django, telegram)
        telegram.webhooks[OTHER_BOT_TOKEN] = OTHER_HOOK
        response = await client.delete(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)

    assert (response.status_code, response.json()) == (200, {"deleted": 4})
    assert await _org_rows(session_factory, DELETED_ORG) == NOTHING
    assert telegram.webhooks == {BOT_TOKEN: "", OTHER_BOT_TOKEN: OTHER_HOOK}
    # Each bot's webhook is read; only the one still pointing at its desk is deleted.
    assert sorted(telegram.methods) == ["deleteWebhook", "getWebhookInfo", "getWebhookInfo"]
    deleted_for = [request.url.path for request in telegram.requests if request.url.path.endswith("/deleteWebhook")]
    assert deleted_for == [f"/bot{BOT_TOKEN}/deleteWebhook"]


def _fail_with(error_type):
    def respond(request):
        raise error_type("telegram is unreachable", request=request)
    return respond


@pytest.mark.parametrize(
    ("method", "respond"),
    [
        pytest.param("getWebhookInfo", _fail_with(httpx.ConnectError), id="telegram down"),
        pytest.param("getWebhookInfo", _fail_with(httpx.ReadTimeout), id="webhook read times out"),
        pytest.param("deleteWebhook", _fail_with(httpx.ReadTimeout), id="webhook delete times out"),
        pytest.param("getWebhookInfo", lambda request: telegram_error(401, "Unauthorized"), id="token rejected"),
        pytest.param("deleteWebhook", lambda request: telegram_error(500, "Internal Server Error"), id="webhook delete fails"),
    ],
)
async def test_purge_deletes_everything_whatever_telegram_answers(settings, session_factory, uow_factory, django, redis_client, key_headers, method, respond):
    telegram = FakeTelegram()
    async with telegram_app(settings, django, redis_client, telegram) as client:
        await _telegram_org(client, uow_factory, django, telegram)
        telegram.respond[method] = respond
        response = await client.delete(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)

    assert (response.status_code, response.json()) == (200, {"deleted": 4})
    assert await _org_rows(session_factory, DELETED_ORG) == NOTHING
    assert method in telegram.methods


@contextlib.contextmanager
def _logs():
    """Every log record written inside the block, with its exception. Added once the app is up:
    its startup replaces the log sinks."""
    records: list[str] = []
    sink_id = logger.add(records.append, level="DEBUG", format="{level} {name} {message} {exception}")
    try:
        yield records
    finally:
        logger.remove(sink_id)


def _retention_warnings(records: list[str]) -> list[str]:
    return [record for record in records if record.startswith(f"WARNING {retention.__name__} ")]


async def test_an_unexpected_error_of_one_desk_neither_stops_the_others_nor_the_purge_nor_reaches_the_log(settings, session_factory, uow_factory, django, redis_client, key_headers):
    # An error's text may carry the bot token or a Telegram URL: only its type may be logged.
    marker = "secret-text-that-must-stay-out-of-the-log"

    def fail_for_the_first_bot(request):
        if request.url.path.startswith(f"/bot{BOT_TOKEN}/"):
            raise RuntimeError(marker)
        return telegram_ok({"url": telegram.webhooks.get(OTHER_BOT_TOKEN, "")})

    telegram = FakeTelegram()
    async with telegram_app(settings, django, redis_client, telegram) as client:
        failing_desk, _ = await _telegram_org(client, uow_factory, django, telegram)
        telegram.respond["getWebhookInfo"] = fail_for_the_first_bot
        with _logs() as records:
            response = await client.delete(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)

    assert (response.status_code, response.json()) == (200, {"deleted": 4})
    assert await _org_rows(session_factory, DELETED_ORG) == NOTHING
    # The other desk's webhook is still removed.
    assert telegram.webhooks[OTHER_BOT_TOKEN] == ""
    warnings = _retention_warnings(records)
    assert len(warnings) == 1
    assert str(failing_desk.id) in warnings[0] and "RuntimeError" in warnings[0]
    assert not any(marker in record for record in records)


async def test_a_telegram_that_never_answers_is_given_up_on_and_the_purge_finishes(settings, session_factory, uow_factory, django, redis_client, key_headers, monkeypatch):
    monkeypatch.setattr(retention, "WEBHOOK_RELEASE_TIMEOUT_SECONDS", 0.3)

    async def never_answer(request):
        await asyncio.Event().wait()

    telegram = FakeTelegram()
    async with telegram_app(settings, django, redis_client, telegram) as client:
        await _telegram_org(client, uow_factory, django, telegram)
        telegram.respond["getWebhookInfo"] = never_answer
        with _logs() as records:
            async with asyncio.timeout(10):
                response = await client.delete(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)

    assert (response.status_code, response.json()) == (200, {"deleted": 4})
    assert await _org_rows(session_factory, DELETED_ORG) == NOTHING
    assert telegram.methods.count("getWebhookInfo") == 2
    warnings = _retention_warnings(records)
    assert len(warnings) == 1
    assert f"org {DELETED_ORG} " in warnings[0]


async def test_purge_releases_at_most_the_configured_number_of_webhooks_at_once(settings, session_factory, uow_factory, django, redis_client, key_headers, monkeypatch):
    monkeypatch.setattr(retention, "WEBHOOK_RELEASE_CONCURRENCY", 2)
    telegram = FakeTelegram()
    tokens = [BOT_TOKEN, OTHER_BOT_TOKEN]
    for bot_id in (333, 444, 555):
        token = f"{bot_id}:{'C' * 35}"
        telegram.bots[token] = {"id": bot_id, "is_bot": True, "first_name": "Extra", "username": f"extra_{bot_id}_bot"}
        tokens.append(token)
    in_flight = peak = 0

    async def count_concurrent(request):
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.05)
        in_flight -= 1
        return telegram_ok({"url": ""})

    async with telegram_app(settings, django, redis_client, telegram) as client:
        for token in tokens:
            await add_telegram_desk(client, uow_factory, django, telegram, token, org_id=DELETED_ORG)
        telegram.requests.clear()
        telegram.respond["getWebhookInfo"] = count_concurrent
        response = await client.delete(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)

    assert (response.status_code, response.json()) == (200, {"deleted": 0})
    assert await _org_rows(session_factory, DELETED_ORG) == NOTHING
    assert telegram.methods.count("getWebhookInfo") == 5
    assert peak == 2


async def test_purge_of_desks_without_telegram_calls_no_telegram(settings, session_factory, uow_factory, django, redis_client, key_headers):
    telegram = FakeTelegram()
    await _store_org(uow_factory, DELETED_ORG)
    await _store_org(uow_factory, DELETED_ORG)
    async with telegram_app(settings, django, redis_client, telegram) as client:
        response = await client.delete(f"{ORGANIZATIONS}/{DELETED_ORG}", headers=key_headers)

    assert (response.status_code, response.json()) == (200, {"deleted": 2})
    assert await _org_rows(session_factory, DELETED_ORG) == NOTHING
    assert telegram.requests == []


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
