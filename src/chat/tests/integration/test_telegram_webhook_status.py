"""Where a connected desk's bot sends its updates, and pointing the bot back at the desk: the
operator API's `telegram/webhook` routes, with Telegram faked."""

import asyncio
import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from common.utils import new_id, utcnow
from infrastructure.crypto.cipher import FernetCipher
from infrastructure.database.repositories import TELEGRAM_DESK_LOCK_SPACE
from loguru import logger
from sqlalchemy import text
from tests.bot_api import add_bot_desk
from tests.errors import first_error
from tests.telegram_api import (
    BOT_TOKEN,
    BOT_USERNAME,
    OPERATOR,
    FakeTelegram,
    add_telegram_desk,
    message_update,
    owner_headers,
    post_update,
    reconnect_answer_lost,
    secret_hashes,
    stored_form,
    telegram_app,
    telegram_error,
    telegram_ok,
    telegram_turn,
    webhook_url,
)

OTHER_HOOK = "https://other.example.com/hook"
OURS = "ours"


@pytest.fixture
def telegram():
    return FakeTelegram()


@pytest.fixture
async def tg_client(settings, session_factory, django, redis_client, telegram):
    async with telegram_app(settings, django, redis_client, telegram) as client:
        yield client


@pytest.fixture
async def desk(tg_client, uow_factory, django, telegram):
    """A desk of org 1 connected to the bot: (binding, webhook secret).

    The EpicStaff secret it was connected with is gone: the desk works from its own copy of the token.
    """
    binding, secret = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    django.secrets.clear()
    telegram.requests.clear()
    django.user_actions.clear()
    return binding, secret


def _path(binding) -> str:
    return f"{OPERATOR}/bindings/{binding.id}/telegram/webhook"


async def _status(client, django, binding, headers=None):
    return await client.get(_path(binding), headers=headers or owner_headers(django, binding.org_id))


async def _reregister(client, django, binding, headers=None):
    return await client.post(_path(binding), headers=headers or owner_headers(django, binding.org_id))


def _raise(error_type):
    def respond(request):
        raise error_type("no answer", request=request)

    return respond


def _webhook_info(result):
    return lambda request: telegram_ok(result)


async def _execute(session_factory, sql: str, **params) -> None:
    async with session_factory() as session:
        await session.execute(text(sql), params)
        await session.commit()


async def _connection(session_factory, binding_id) -> tuple:
    """What the desk stores of its connection: bot, token ciphertext, secret hash, connected at."""
    async with session_factory() as session:
        return tuple((await session.execute(text(
            "SELECT telegram_bot_id, telegram_token_encrypted, telegram_secret_hash, telegram_connected_at FROM binding WHERE id = :id"
        ), {"id": binding_id})).one())


async def _token_undecryptable(session_factory, binding_id) -> None:
    """The stored token encrypted under a key the chat no longer has, as after CHAT_ENCRYPTION_KEY was replaced."""
    foreign = FernetCipher("another-chat-encryption-key-456789").encrypt(BOT_TOKEN)
    await _execute(session_factory, "UPDATE binding SET telegram_token_encrypted = :foreign WHERE id = :id", foreign=foreign, id=binding_id)


def _watcher(django, name: str, user_id: int, chats_in_org_1: list[str]) -> tuple[dict, dict]:
    """A user with `chats_in_org_1` in org 1 and every chats permission in org 2: their headers for each org."""
    django.users[name] = {"active": True, "user_id": user_id, "email": f"{name}@x", "scopes": [], "org_ids": [1, 2], "is_superadmin": False}
    django.permissions[(name, 1)] = {"chats": chats_in_org_1}
    django.permissions[(name, 2)] = {"chats": ["read", "update"]}
    return {"Authorization": f"Bearer {name}", "X-Organization-Id": "1"}, {"Authorization": f"Bearer {name}", "X-Organization-Id": "2"}


def _iso(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value


# ---- reading where the bot sends its updates -----------------------------------------------------

@pytest.mark.parametrize(("info", "expected"), [
    (
        {"url": OURS, "pending_update_count": 4, "last_error_message": "Connection timed out", "last_error_date": 1700000000},
        {"url": OURS, "points_here": True, "pending_update_count": 4, "last_error_message": "Connection timed out", "last_error_at": datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)},
    ),
    (
        {"url": OTHER_HOOK, "pending_update_count": "4", "last_error_message": 12, "last_error_date": "yesterday"},
        {"url": OTHER_HOOK, "points_here": False, "pending_update_count": 0, "last_error_message": None, "last_error_at": None},
    ),
    ({"url": OTHER_HOOK}, {"url": OTHER_HOOK, "points_here": False, "pending_update_count": 0, "last_error_message": None, "last_error_at": None}),
    # bool is an int in Python; Telegram never sends one for a count or a date.
    (
        {"url": OURS, "pending_update_count": True, "last_error_date": True},
        {"url": OURS, "points_here": True, "pending_update_count": 0, "last_error_message": None, "last_error_at": None},
    ),
    # A date of 0 is Telegram's "no error yet", not 1970.
    (
        {"url": OURS, "pending_update_count": 0, "last_error_date": 0, "last_error_message": ""},
        {"url": OURS, "points_here": True, "pending_update_count": 0, "last_error_message": None, "last_error_at": None},
    ),
    (
        {"url": OURS, "last_error_message": "Connection refused", "last_error_date": 10**20},
        {"url": OURS, "points_here": True, "pending_update_count": 0, "last_error_message": "Connection refused", "last_error_at": None},
    ),
    (
        {"url": OURS, "last_error_message": "Connection refused", "last_error_date": -(10**20)},
        {"url": OURS, "points_here": True, "pending_update_count": 0, "last_error_message": "Connection refused", "last_error_at": None},
    ),
], ids=["pending and last error", "fields of another type", "fields missing", "bools", "zero date and empty message", "date past datetime's range", "date before datetime's range"])
async def test_the_status_tells_where_the_bot_sends_its_updates_and_whether_that_is_the_desk(tg_client, django, telegram, desk, info, expected):
    binding, _ = desk
    own = webhook_url(binding.id)
    answer = {key: (own if value == OURS else value) for key, value in info.items()}
    telegram.respond["getWebhookInfo"] = _webhook_info(answer)
    response = await _status(tg_client, django, binding)
    assert response.status_code == 200, response.text
    shown = response.json()
    shown["last_error_at"] = _iso(shown["last_error_at"])
    assert shown == {**expected, "url": own if expected["url"] == OURS else expected["url"]}
    assert telegram.methods == ["getWebhookInfo"]


async def test_the_status_reads_the_bots_real_webhook(tg_client, django, telegram, desk):
    binding, _ = desk
    assert (await _status(tg_client, django, binding)).json()["points_here"] is True
    telegram.webhooks[BOT_TOKEN] = OTHER_HOOK
    shown = (await _status(tg_client, django, binding)).json()
    assert (shown["url"], shown["points_here"]) == (OTHER_HOOK, False)
    telegram.webhooks[BOT_TOKEN] = ""
    shown = (await _status(tg_client, django, binding)).json()
    assert (shown["url"], shown["points_here"]) == ("", False)


@pytest.mark.parametrize(("respond", "status", "code"), [
    (_webhook_info({"has_custom_certificate": False}), 502, "telegram_unavailable"),
    (_webhook_info({"url": None}), 502, "telegram_unavailable"),
    (_webhook_info(True), 502, "telegram_unavailable"),
    (lambda request: telegram_error(401, "Unauthorized"), 400, "telegram_token_rejected"),
    (lambda request: telegram_error(404, "Not Found"), 400, "telegram_token_rejected"),
    (_raise(httpx.ReadTimeout), 502, "telegram_unavailable"),
    (lambda request: telegram_error(500, "Internal Server Error"), 502, "telegram_unavailable"),
], ids=["no url", "url null", "result not an object", "401", "404", "timeout", "500"])
async def test_the_status_without_a_usable_answer_from_telegram(tg_client, django, telegram, desk, respond, status, code):
    binding, _ = desk
    telegram.respond["getWebhookInfo"] = respond
    response = await _status(tg_client, django, binding)
    assert (response.status_code, first_error(response)["code"]) == (status, code), response.text
    assert BOT_TOKEN not in response.text


# ---- pointing the bot back at the desk -----------------------------------------------------------

@pytest.mark.parametrize(("current_webhook", "drops_held_updates"), [
    (OTHER_HOOK, True),
    ("", True),
    # Updates Telegram holds for the desk's own webhook are its customers' unread messages.
    (OURS, False),
], ids=["set elsewhere", "none", "already the desk's"])
async def test_reregistering_points_the_bot_at_the_desk_again_under_a_secret_recorded_first(tg_client, session_factory, django, telegram, desk, current_webhook, drops_held_updates):
    binding, old_secret = desk
    if current_webhook != OURS:
        telegram.webhooks[BOT_TOKEN] = current_webhook
    pending_when_set: list = []

    async def record_the_pending_secret_then_set(request):
        # Telegram may take the webhook and its answer be lost: the secret must be known to the desk by then.
        pending_when_set.append((await secret_hashes(session_factory, binding.id))[1])
        telegram.webhooks[BOT_TOKEN] = json.loads(request.content)["url"]
        return telegram_ok(True)

    telegram.respond["setWebhook"] = record_the_pending_secret_then_set
    response = await _reregister(tg_client, django, binding)
    assert response.status_code == 200, response.text
    [registered] = telegram.calls("setWebhook")
    assert (registered["url"], registered["drop_pending_updates"]) == (webhook_url(binding.id), drops_held_updates)
    new_secret = registered["secret_token"]
    assert pending_when_set == [stored_form(new_secret)]
    shown = response.json()["telegram"]
    assert (shown["bot_username"], shown["webhook_url"]) == (BOT_USERNAME, webhook_url(binding.id))
    assert telegram.webhooks[BOT_TOKEN] == webhook_url(binding.id)
    # Stored, the secret is the desk's and no longer pending.
    assert await secret_hashes(session_factory, binding.id) == (stored_form(new_secret), None)
    assert (await post_update(tg_client, binding.id, new_secret, message_update(42, "hi"))).status_code == 200
    stale = await post_update(tg_client, binding.id, old_secret, message_update(42, "stale"))
    assert (stale.status_code, first_error(stale)["code"]) == (401, "invalid_telegram_secret")


async def test_reregistering_after_a_lost_answer_sends_the_pending_secret_again(tg_client, session_factory, django, telegram, desk):
    binding, _ = desk
    lost_secret = await reconnect_answer_lost(tg_client, django, binding, telegram)
    telegram.webhooks[BOT_TOKEN] = OTHER_HOOK
    assert (await _reregister(tg_client, django, binding)).status_code == 200
    assert telegram.secret == lost_secret
    assert await secret_hashes(session_factory, binding.id) == (stored_form(lost_secret), None)


async def test_reregistering_keeps_the_desks_pending_pushes_and_clears_its_backoff(tg_client, uow_factory, session_factory, django, telegram, desk):
    binding, secret = desk
    await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, {"reply": "Hello"})
    telegram.respond["sendMessage"] = lambda request: telegram_error(500, "Internal Server Error")
    await tg_client.app.state.deliverer.run_once(utcnow())
    async with session_factory() as session:
        assert await session.scalar(text("SELECT count(*) FROM delivery_backoff WHERE binding_id = :id"), {"id": binding.id}) == 1
    telegram.webhooks[BOT_TOKEN] = OTHER_HOOK
    assert (await _reregister(tg_client, django, binding)).status_code == 200
    async with session_factory() as session:
        status = (await session.execute(text("SELECT delivery_failing_since, delivery_last_error FROM binding WHERE id = :id"), {"id": binding.id})).one()
        held = await session.scalar(text("SELECT count(*) FROM delivery_backoff WHERE binding_id = :id"), {"id": binding.id})
        pending = await session.scalar(text("SELECT count(*) FROM delivery WHERE binding_id = :id"), {"id": binding.id})
    # The same bot's chats: the reply still waiting reaches them.
    assert (tuple(status), held, pending) == ((None, ""), 0, 1)


async def test_reregistering_is_recorded_once_as_updated_without_token_or_secret(tg_client, django, telegram, desk):
    binding, _ = desk
    telegram.webhooks[BOT_TOKEN] = OTHER_HOOK
    assert (await _reregister(tg_client, django, binding)).status_code == 200
    assert [(record["action"], record["target_type"], record["target_id"]) for record in django.user_actions] == [("updated", "desk", str(binding.id))]
    recorded = json.dumps(django.user_actions)
    assert BOT_TOKEN not in recorded and telegram.secret not in recorded


@pytest.mark.parametrize(("method", "respond", "status", "code"), [
    ("getMe", lambda request: telegram_error(401, "Unauthorized"), 400, "telegram_token_rejected"),
    ("getMe", _raise(httpx.ReadTimeout), 502, "telegram_unavailable"),
    ("getWebhookInfo", lambda request: telegram_error(500, "Internal Server Error"), 502, "telegram_unavailable"),
    ("setWebhook", lambda request: telegram_error(500, "Internal Server Error"), 502, "telegram_unavailable"),
], ids=["token rejected", "getMe timeout", "getWebhookInfo 500", "setWebhook 500"])
async def test_reregistering_that_telegram_refuses_leaves_the_desks_connection(tg_client, session_factory, django, telegram, desk, method, respond, status, code):
    binding, secret = desk
    telegram.webhooks[BOT_TOKEN] = OTHER_HOOK
    connection_before = await _connection(session_factory, binding.id)
    telegram.respond[method] = respond
    response = await _reregister(tg_client, django, binding)
    assert (response.status_code, first_error(response)["code"]) == (status, code), response.text
    assert await _connection(session_factory, binding.id) == connection_before
    # Only a secret Telegram was asked to take is left pending: it may hold it.
    sent = [call["secret_token"] for call in telegram.calls("setWebhook")]
    assert (await secret_hashes(session_factory, binding.id))[1] == (stored_form(sent[0]) if sent else None)
    assert (await post_update(tg_client, binding.id, secret, message_update(42, "hi"))).status_code == 200
    assert django.user_actions == []


async def test_reregistering_while_a_telegram_change_of_the_desk_runs_is_refused_at_once(tg_client, session_factory, django, telegram, desk):
    binding, _ = desk
    async with session_factory() as session:
        await session.execute(text("SELECT pg_advisory_xact_lock(CAST(:space AS integer), hashtext(:key))"), {"space": TELEGRAM_DESK_LOCK_SPACE, "key": str(binding.id)})
        # A refusal comes at once; a request waiting for the lock would not answer before it is let go.
        response = await asyncio.wait_for(_reregister(tg_client, django, binding), 3)
        await session.rollback()
    assert (response.status_code, first_error(response)["code"]) == (409, "telegram_change_in_progress"), response.text
    assert telegram.requests == []


async def test_reregistering_without_a_public_https_address_asks_nothing_of_telegram(settings, session_factory, uow_factory, django, redis_client, telegram):
    async with telegram_app(settings, django, redis_client, telegram) as client:
        binding, _ = await add_telegram_desk(client, uow_factory, django, telegram)
    telegram.requests.clear()
    async with telegram_app(settings, django, redis_client, telegram, base_url="http://localhost") as insecure_client:
        response = await _reregister(insecure_client, django, binding)
    assert (response.status_code, first_error(response)["code"]) == (409, "telegram_needs_https")
    assert telegram.requests == []


# ---- both routes ---------------------------------------------------------------------------------

@pytest.mark.parametrize("call", [_status, _reregister], ids=["status", "reregister"])
async def test_a_desk_without_telegram_has_no_webhook(tg_client, uow_factory, django, telegram, call):
    binding, _ = await add_bot_desk(tg_client, uow_factory, django, with_key=False)
    response = await call(tg_client, django, binding)
    assert (response.status_code, first_error(response)["code"]) == (409, "telegram_not_connected"), response.text
    assert telegram.requests == []


@pytest.mark.parametrize("call", [_status, _reregister], ids=["status", "reregister"])
async def test_a_stored_token_no_key_decrypts_is_rejected_without_calling_telegram(tg_client, session_factory, django, telegram, desk, call):
    binding, _ = desk
    await _token_undecryptable(session_factory, binding.id)
    response = await call(tg_client, django, binding)
    assert (response.status_code, first_error(response)["code"]) == (400, "telegram_token_rejected"), response.text
    assert telegram.requests == []


@pytest.mark.parametrize("call", [_status, _reregister], ids=["status", "reregister"])
async def test_another_orgs_or_an_unknown_desk_is_404(tg_client, uow_factory, django, telegram, call):
    other_orgs, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram, org_id=2)
    telegram.requests.clear()
    for binding in (other_orgs, SimpleNamespace(id=new_id(), org_id=1)):
        response = await call(tg_client, django, binding, headers=owner_headers(django, 1))
        assert (response.status_code, first_error(response)["code"]) == (404, "not_found"), response.text
    assert telegram.requests == []


async def test_the_status_needs_chats_read_and_reregistering_chats_update(tg_client, django, telegram, desk):
    binding, _ = desk
    reader, _ = _watcher(django, "reader", 5, ["read"])
    assert (await _status(tg_client, django, binding, headers=reader)).status_code == 200
    refused = await _reregister(tg_client, django, binding, headers=reader)
    assert (refused.status_code, first_error(refused)["code"]) == (403, "forbidden")
    assert telegram.calls("setWebhook") == []
    no_access, outsider = _watcher(django, "stranger", 6, [])
    assert (await _status(tg_client, django, binding, headers=no_access)).status_code == 403
    for call in (_status, _reregister):
        hidden = await call(tg_client, django, binding, headers=outsider)
        assert (hidden.status_code, first_error(hidden)["code"]) == (404, "not_found"), call.__name__


async def test_the_token_reaches_no_response_or_log_record(tg_client, session_factory, django, telegram, desk, caplog):
    binding, _ = desk
    records: list[str] = []
    sink_id = logger.add(records.append, level="DEBUG", format="{message} {exception}")
    # httpx logs every request line, URL included, at INFO.
    caplog.set_level(logging.INFO)
    responses = []
    try:
        telegram.webhooks[BOT_TOKEN] = OTHER_HOOK
        responses.append(await _status(tg_client, django, binding))
        responses.append(await _reregister(tg_client, django, binding))
        telegram.respond["getWebhookInfo"] = lambda request: telegram_error(401, "Unauthorized")
        responses.append(await _status(tg_client, django, binding))
        telegram.respond["getMe"] = _raise(httpx.ReadTimeout)
        responses.append(await _reregister(tg_client, django, binding))
        await _token_undecryptable(session_factory, binding.id)
        responses.append(await _status(tg_client, django, binding))
        responses.append(await _reregister(tg_client, django, binding))
    finally:
        logger.remove(sink_id)
    assert [response.status_code for response in responses] == [200, 200, 400, 502, 400, 400]
    assert [response for response in responses if BOT_TOKEN in response.text] == []
    logged = records + [record.getMessage() for record in caplog.records]
    assert [record for record in logged if BOT_TOKEN in record] == []
