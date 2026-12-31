"""Connecting a desk to a Telegram bot and disconnecting it: the operator API side of the built-in
Telegram connector, with Telegram faked."""

import asyncio
import contextlib
import json
import logging
import re
from types import SimpleNamespace

import httpx
import pytest
from common.utils import new_id, utcnow
from infrastructure.crypto.cipher import FernetCipher
from infrastructure.database.repositories import TELEGRAM_BOT_LOCK_SPACE, TELEGRAM_DESK_LOCK_SPACE
from loguru import logger
from settings import load_settings
from sqlalchemy import text
from src.shared.envtools import Env
from tests.bot_api import DELIVERY_URL, KEY_HOLDER, add_bot_desk, desk_admin
from tests.errors import first_error
from tests.fake_django import seal
from tests.telegram_api import (
    BOT_ID,
    BOT_TOKEN,
    BOT_USERNAME,
    OPERATOR,
    OTHER_BOT_TOKEN,
    OTHER_BOT_USERNAME,
    TELEGRAM_HOST,
    FakeTelegram,
    add_telegram_desk,
    connect,
    disconnect,
    owner_headers,
    post_update,
    message_update,
    pending_secret_encrypted,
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
REPLY = {"reply": "Hello"}


@pytest.fixture
def telegram():
    return FakeTelegram()


@pytest.fixture
async def tg_client(settings, session_factory, django, redis_client, telegram):
    async with telegram_app(settings, django, redis_client, telegram) as client:
        yield client


async def _desk(client, uow_factory, django, **overrides):
    """A live desk of org 1 without a bot key and without Telegram."""
    binding, _ = await add_bot_desk(client, uow_factory, django, with_key=False, **overrides)
    return binding


async def _shown(client, django, binding):
    """The desk's `telegram` as the operator API shows it."""
    response = await client.get(f"{OPERATOR}/bindings/{binding.id}", headers=owner_headers(django, binding.org_id))
    assert response.status_code == 200, response.text
    return response.json()["telegram"]


async def _stored_row(session_factory, binding_id) -> str:
    async with session_factory() as session:
        return await session.scalar(text("SELECT row_to_json(binding)::text FROM binding WHERE id = :id"), {"id": binding_id})


async def _delivery_count(session_factory) -> int:
    async with session_factory() as session:
        return await session.scalar(text("SELECT count(*) FROM delivery"))


def _raise(error_type):
    def respond(request):
        raise error_type("no answer", request=request)

    return respond


# ---- connecting ----------------------------------------------------------------------------------

async def test_connect_checks_the_bot_registers_our_webhook_and_stores_neither_token_nor_secret(settings, tg_client, uow_factory, session_factory, django, telegram):
    binding = await _desk(tg_client, uow_factory, django)
    response = await connect(tg_client, django, binding)
    assert response.status_code == 200, response.text
    shown = response.json()["telegram"]
    assert set(shown) == {"bot_username", "webhook_url", "connected_at"}
    assert (shown["bot_username"], shown["webhook_url"]) == (BOT_USERNAME, webhook_url(binding.id))
    assert shown["connected_at"]
    [registered] = telegram.calls("setWebhook")
    assert registered["url"] == webhook_url(binding.id)
    secret = registered["secret_token"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{32,256}", secret), secret
    assert sorted(registered["allowed_updates"]) == ["callback_query", "message"]
    assert registered["drop_pending_updates"] is True
    # Only Telegram's own API is ever called.
    assert {(request.url.scheme, request.url.host) for request in telegram.requests} == {("https", TELEGRAM_HOST)}
    stored = await _stored_row(session_factory, binding.id)
    [sealed] = django.sealed_values
    assert BOT_TOKEN not in stored and secret not in stored and sealed not in stored
    # The desk's own copy of the token, under the chat's key.
    assert FernetCipher(settings.CHAT_ENCRYPTION_KEY).decrypt(json.loads(stored)["telegram_token_encrypted"]) == BOT_TOKEN
    read = await tg_client.get(f"{OPERATOR}/bindings/{binding.id}", headers=owner_headers(django))
    listed = await tg_client.get(f"{OPERATOR}/bindings", headers=owner_headers(django))
    for answer in (response, read, listed):
        assert BOT_TOKEN not in answer.text and secret not in answer.text and sealed not in answer.text
    assert read.json()["telegram"] == shown


async def test_connect_asks_epicstaff_for_the_secret_with_the_system_key_naming_the_operator_and_their_org(settings, tg_client, uow_factory, django):
    binding = await _desk(tg_client, uow_factory, django, org_id=2)
    response = await connect(tg_client, django, binding)
    assert response.status_code == 200, response.text
    [asked] = django.sealed_value_requests
    assert asked.headers["X-Api-Key"] == settings.DJANGO_API_KEY
    assert json.loads(asked.content) == {"token": KEY_HOLDER, "org_id": 2, "secret_id": django.add_secret(BOT_TOKEN, 2)}


async def test_no_database_transaction_is_open_while_epicstaff_answers_with_the_secret(tg_client, uow_factory, session_factory, django):
    # A slow EpicStaff must hold neither a pooled connection nor the desk's Telegram lock.
    binding = await _desk(tg_client, uow_factory, django)
    open_transactions = []

    async def count_open_transactions_then_answer(request):
        async with session_factory() as session:
            open_transactions.append(await session.scalar(text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND backend_type = 'client backend' "
                "AND xact_start IS NOT NULL AND pid <> pg_backend_pid()"
            )))
        return httpx.Response(200, json={"value": seal(BOT_TOKEN)})

    django.respond_sealed_value = count_open_transactions_then_answer
    response = await connect(tg_client, django, binding)
    assert response.status_code == 200, response.text
    assert open_transactions == [0]


async def test_a_value_sealed_with_a_previous_transport_key_still_connects(session_factory, uow_factory, settings, django, redis_client, telegram, monkeypatch):
    # The transport key was replaced, and EpicStaff has not restarted on the new one yet.
    monkeypatch.setenv("SECRETS_TRANSPORT_KEY", "a-newer-transport-key-0123456789")
    monkeypatch.setenv("SECRETS_TRANSPORT_PREVIOUS_KEYS", "an-older-transport-key-012345678, the-previous-transport-key-01234")
    rotated = load_settings(Env()).model_copy(update={"CHAT_DB_NAME": settings.CHAT_DB_NAME})
    django.respond_sealed_value = lambda request: httpx.Response(200, json={"value": seal(BOT_TOKEN, "the-previous-transport-key-01234")})
    async with telegram_app(rotated, django, redis_client, telegram) as client:
        response = await connect(client, django, await _desk(client, uow_factory, django))
    assert response.status_code == 200, response.text
    assert response.json()["telegram"]["bot_username"] == BOT_USERNAME


def _answer(status: int, **content):
    return lambda request: httpx.Response(status, **content)


@pytest.mark.parametrize(("answer", "status", "code", "attr"), [
    (_answer(401, json={"code": "invalid_token"}), 401, "invalid_token", None),
    (_answer(403, json={"code": "permission_denied"}), 403, "secret_use_forbidden", "secret_id"),
    (_answer(404, json={"code": "not_found"}), 400, "unknown_secret", "secret_id"),
    (_answer(400, json={"code": "validation_error"}), 503, "upstream_unavailable", None),
    (_answer(500), 503, "upstream_unavailable", None),
    (_answer(302, headers={"Location": "/login/"}), 503, "upstream_unavailable", None),
    (_raise(httpx.ReadTimeout), 503, "upstream_unavailable", None),
    (_raise(httpx.ConnectError), 503, "upstream_unavailable", None),
    (_answer(200, text="<html></html>"), 503, "upstream_unavailable", None),
    (_answer(200, json=["value"]), 503, "upstream_unavailable", None),
    (_answer(200, json={}), 503, "upstream_unavailable", None),
    (_answer(200, json={"value": None}), 503, "upstream_unavailable", None),
    (_answer(200, json={"value": 7}), 503, "upstream_unavailable", None),
    (_answer(200, json={"value": OTHER_BOT_TOKEN}), 503, "upstream_unavailable", None),
    (_answer(200, json={"value": seal(OTHER_BOT_TOKEN, "another-deployments-transport-key")}), 503, "upstream_unavailable", None),
], ids=[
    "401", "403", "404", "400", "500", "a redirect", "timeout", "unreachable", "not JSON", "not an object",
    "no value", "a null value", "a number", "a value not sealed", "sealed with another key",
])
async def test_a_secret_epicstaff_does_not_hand_over_leaves_the_desk_on_its_bot_and_calls_no_telegram(tg_client, uow_factory, session_factory, django, telegram, answer, status, code, attr):
    binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    before = await _stored_row(session_factory, binding.id)
    telegram.requests.clear()
    django.user_actions.clear()
    django.respond_sealed_value = answer
    response = await connect(tg_client, django, binding, OTHER_BOT_TOKEN)
    refusal = first_error(response)
    assert (response.status_code, refusal["code"], refusal["attr"]) == (status, code, attr), response.text
    assert OTHER_BOT_TOKEN not in response.text
    assert telegram.requests == []
    assert await _stored_row(session_factory, binding.id) == before
    assert django.user_actions == []


@pytest.mark.parametrize("token", ["abc", "1:short", "1:x/../y" + "a" * 30], ids=["no colon", "too short", "a path"])
async def test_a_secret_that_holds_no_bot_token_is_refused_before_telegram_is_called(tg_client, uow_factory, django, telegram, token):
    binding = await _desk(tg_client, uow_factory, django)
    response = await connect(tg_client, django, binding, token)
    assert (response.status_code, first_error(response)["code"], first_error(response)["attr"]) == (400, "validation_error", "secret_id")
    # Another secret chosen by mistake: its value is not shown.
    assert token not in response.text
    assert telegram.requests == []
    assert await _shown(tg_client, django, binding) is None


@pytest.mark.parametrize(("method", "respond", "status", "code"), [
    ("getMe", lambda request: telegram_error(401, "Unauthorized"), 400, "telegram_token_rejected"),
    ("getMe", lambda request: telegram_error(404, "Not Found"), 400, "telegram_token_rejected"),
    ("getMe", _raise(httpx.ReadTimeout), 502, "telegram_unavailable"),
    ("getMe", _raise(httpx.ConnectError), 502, "telegram_unavailable"),
    ("getMe", lambda request: telegram_error(500, "Internal Server Error"), 502, "telegram_unavailable"),
    ("getMe", lambda request: telegram_error(429, "Too Many Requests", retry_after=5), 502, "telegram_unavailable"),
    ("getMe", lambda request: httpx.Response(200, json={"ok": False, "error_code": 200, "description": "odd"}), 502, "telegram_unavailable"),
    ("getWebhookInfo", _raise(httpx.ReadTimeout), 502, "telegram_unavailable"),
    ("setWebhook", lambda request: telegram_error(500, "Internal Server Error"), 502, "telegram_unavailable"),
], ids=["getMe 401", "getMe 404", "getMe timeout", "getMe unreachable", "getMe 500", "getMe 429", "getMe ok false", "getWebhookInfo timeout", "setWebhook 500"])
async def test_a_rejected_token_or_an_unreachable_telegram_connects_nothing(tg_client, uow_factory, session_factory, django, telegram, method, respond, status, code):
    binding = await _desk(tg_client, uow_factory, django)
    telegram.respond[method] = respond
    response = await connect(tg_client, django, binding)
    assert (response.status_code, first_error(response)["code"]) == (status, code), response.text
    if code == "telegram_token_rejected":
        assert first_error(response)["attr"] == "secret_id"
        assert telegram.calls("setWebhook") == []
    assert BOT_TOKEN not in response.text
    assert await _shown(tg_client, django, binding) is None
    assert BOT_TOKEN not in await _stored_row(session_factory, binding.id)


async def test_a_redirect_from_telegram_is_not_followed_and_connects_nothing(tg_client, uow_factory, django, telegram):
    binding = await _desk(tg_client, uow_factory, django)
    telegram.respond["getMe"] = lambda request: httpx.Response(302, headers={"Location": "https://elsewhere.example/steal"})
    response = await connect(tg_client, django, binding)
    assert response.status_code >= 400, response.text
    assert [request.url.host for request in telegram.requests] == [TELEGRAM_HOST]
    assert await _shown(tg_client, django, binding) is None


@pytest.mark.parametrize("base_url", ["http://localhost", "https://chat.example.com:8080"], ids=["not https", "a port Telegram refuses"])
async def test_without_a_public_https_address_nothing_is_asked_of_telegram(settings, session_factory, uow_factory, django, redis_client, telegram, base_url):
    async with telegram_app(settings, django, redis_client, telegram, base_url=base_url) as client:
        binding = await _desk(client, uow_factory, django)
        response = await connect(client, django, binding)
        assert (response.status_code, first_error(response)["code"]) == (409, "telegram_needs_https")
        assert await _shown(client, django, binding) is None
    assert telegram.requests == []


async def test_a_webhook_set_elsewhere_is_reported_and_replaced_only_when_asked(tg_client, uow_factory, django, telegram):
    binding = await _desk(tg_client, uow_factory, django)
    telegram.webhooks[BOT_TOKEN] = OTHER_HOOK
    refused = await connect(tg_client, django, binding)
    assert (refused.status_code, first_error(refused)["code"]) == (409, "telegram_webhook_conflict")
    assert first_error(refused)["context"]["current_url"] == OTHER_HOOK
    assert telegram.calls("setWebhook") == []
    assert telegram.webhooks[BOT_TOKEN] == OTHER_HOOK
    assert await _shown(tg_client, django, binding) is None

    replaced = await connect(tg_client, django, binding, replace_webhook=True)
    assert replaced.status_code == 200, replaced.text
    assert [call["url"] for call in telegram.calls("setWebhook")] == [webhook_url(binding.id)]
    assert replaced.json()["telegram"]["bot_username"] == BOT_USERNAME


async def test_reconnecting_the_same_desk_is_no_conflict_and_issues_a_new_secret(tg_client, uow_factory, session_factory, django, telegram):
    binding, first_secret = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    again = await connect(tg_client, django, binding)
    assert again.status_code == 200, again.text
    second_secret = telegram.secret
    assert len(telegram.calls("setWebhook")) == 2 and second_secret != first_secret
    # The bot already posts to the desk: what Telegram holds for it are the desk's customers' unread messages.
    assert telegram.calls("setWebhook")[-1]["drop_pending_updates"] is False
    # Stored, the new secret is no longer pending.
    assert await secret_hashes(session_factory, binding.id) == (stored_form(second_secret), None)
    stale = await post_update(tg_client, binding.id, first_secret, message_update(42, "hi"))
    assert (stale.status_code, first_error(stale)["code"]) == (401, "invalid_telegram_secret")
    assert (await post_update(tg_client, binding.id, second_secret, message_update(42, "hi"))).status_code == 200


@pytest.mark.parametrize(("old_webhook", "old_webhook_after"), [
    ("ours", ""),
    (OTHER_HOOK, OTHER_HOOK),
], ids=["still the desk's", "set elsewhere since"])
async def test_switching_the_desk_to_another_bot_removes_the_old_bots_webhook_only_when_it_is_the_desks(tg_client, uow_factory, django, telegram, old_webhook, old_webhook_after):
    binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    if old_webhook != "ours":
        telegram.webhooks[BOT_TOKEN] = old_webhook
    switched = await connect(tg_client, django, binding, OTHER_BOT_TOKEN)
    assert switched.status_code == 200, switched.text
    assert switched.json()["telegram"]["bot_username"] == OTHER_BOT_USERNAME
    assert telegram.webhooks[OTHER_BOT_TOKEN] == webhook_url(binding.id)
    # The old bot would otherwise keep posting here under a secret the desk no longer holds.
    assert telegram.webhooks[BOT_TOKEN] == old_webhook_after
    assert telegram.methods.count("deleteWebhook") == (1 if old_webhook == "ours" else 0)


async def test_a_bot_serves_one_desk_and_another_orgs_desk_is_not_named(tg_client, uow_factory, django, telegram):
    await add_telegram_desk(tg_client, uow_factory, django, telegram, name="Alpha desk")
    same_org = await _desk(tg_client, uow_factory, django, name="Beta desk")
    other_org = await _desk(tg_client, uow_factory, django, name="Gamma desk", org_id=2)
    refused = await connect(tg_client, django, same_org)
    assert (refused.status_code, first_error(refused)["code"]) == (409, "telegram_bot_in_use")
    assert first_error(refused)["context"]["desk_name"] == "Alpha desk"
    hidden = await connect(tg_client, django, other_org)
    assert (hidden.status_code, first_error(hidden)["code"]) == (409, "telegram_bot_in_use")
    assert not (first_error(hidden)["context"] or {}).get("desk_name")
    assert "Alpha desk" not in hidden.text
    assert len(telegram.calls("setWebhook")) == 1
    for desk in (same_org, other_org):
        assert await _shown(tg_client, django, desk) is None


async def test_a_desk_uses_the_bot_api_or_telegram_never_both(tg_client, uow_factory, django, telegram):
    keyed, _ = await add_bot_desk(tg_client, uow_factory, django)
    refused = await connect(tg_client, django, keyed)
    assert (refused.status_code, first_error(refused)["code"]) == (409, "bot_api_enabled")
    assert telegram.requests == []
    assert await _shown(tg_client, django, keyed) is None

    connected, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    key_refused = await tg_client.post(f"{OPERATOR}/bindings/{connected.id}/bot-key", headers=owner_headers(django))
    assert (key_refused.status_code, first_error(key_refused)["code"]) == (409, "telegram_connected")
    shown = (await tg_client.get(f"{OPERATOR}/bindings/{connected.id}", headers=owner_headers(django))).json()
    assert shown["bot_api_enabled"] is False and shown["telegram"]["bot_username"] == BOT_USERNAME


# ---- disconnecting -------------------------------------------------------------------------------

async def test_disconnect_removes_our_webhook_erases_the_bot_and_drops_pending_pushes(tg_client, uow_factory, session_factory, django, telegram):
    binding, secret = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, REPLY)
    assert await _delivery_count(session_factory) == 1
    response = await disconnect(tg_client, django, binding)
    assert response.status_code == 204, response.text
    assert telegram.methods.count("deleteWebhook") == 1
    assert telegram.webhooks[BOT_TOKEN] == ""
    assert await _shown(tg_client, django, binding) is None
    assert await _delivery_count(session_factory) == 0
    stale = await post_update(tg_client, binding.id, secret, message_update(42, "hi"))
    assert (stale.status_code, first_error(stale)["code"]) == (401, "invalid_telegram_secret")
    # The bot is free again.
    other = await _desk(tg_client, uow_factory, django)
    assert (await connect(tg_client, django, other)).status_code == 200


async def test_disconnect_leaves_a_webhook_someone_else_set(tg_client, uow_factory, django, telegram):
    binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    telegram.webhooks[BOT_TOKEN] = OTHER_HOOK
    assert (await disconnect(tg_client, django, binding)).status_code == 204
    assert "deleteWebhook" not in telegram.methods
    assert telegram.webhooks[BOT_TOKEN] == OTHER_HOOK
    assert await _shown(tg_client, django, binding) is None


async def test_disconnect_succeeds_while_telegram_is_down(tg_client, uow_factory, session_factory, django, telegram):
    binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    for method in ("getWebhookInfo", "deleteWebhook"):
        telegram.respond[method] = _raise(httpx.ConnectError)
    assert (await disconnect(tg_client, django, binding)).status_code == 204
    assert await _shown(tg_client, django, binding) is None
    assert BOT_TOKEN not in await _stored_row(session_factory, binding.id)


async def test_disconnecting_a_desk_not_connected_is_204_and_records_nothing(tg_client, uow_factory, django, telegram):
    binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    assert (await disconnect(tg_client, django, binding)).status_code == 204
    django.user_actions.clear()
    telegram.requests.clear()
    again = await disconnect(tg_client, django, binding)
    assert again.status_code == 204, again.text
    assert django.user_actions == []
    assert telegram.requests == []


async def _delivery_status(session_factory, binding_id):
    """The desk's push status: (failing since, last error, held by a backoff)."""
    async with session_factory() as session:
        failing_since, last_error = (await session.execute(text("SELECT delivery_failing_since, delivery_last_error FROM binding WHERE id = :id"), {"id": binding_id})).one()
        held = await session.scalar(text("SELECT count(*) FROM delivery_backoff WHERE binding_id = :id"), {"id": binding_id})
    return failing_since, last_error, held


async def _failing_telegram_desk(client, uow_factory, session_factory, django, telegram, **overrides):
    """A connected desk with one pending push Telegram answered 500: its status reads failing."""
    binding, secret = await add_telegram_desk(client, uow_factory, django, telegram, **overrides)
    await telegram_turn(client, uow_factory, session_factory, binding, secret, 42, REPLY)
    telegram.respond["sendMessage"] = lambda request: telegram_error(500, "Internal Server Error")
    await client.app.state.deliverer.run_once(utcnow())
    failing_since, last_error, held = await _delivery_status(session_factory, binding.id)
    assert failing_since is not None and (last_error, held) == ("HTTP 500", 1)
    assert await _delivery_count(session_factory) == 1
    return binding


async def test_disconnect_clears_the_desks_stale_delivery_failure(tg_client, uow_factory, session_factory, django, telegram):
    binding = await _failing_telegram_desk(tg_client, uow_factory, session_factory, django, telegram)
    assert (await disconnect(tg_client, django, binding)).status_code == 204
    assert await _delivery_status(session_factory, binding.id) == (None, "", 0)


async def test_clearing_the_delivery_url_of_a_telegram_desk_keeps_its_pushes_and_status(tg_client, uow_factory, session_factory, django, telegram):
    # The URL is the bot API's; a Telegram desk's pushes do not go to it.
    binding = await _failing_telegram_desk(tg_client, uow_factory, session_factory, django, telegram, delivery_url=DELIVERY_URL)
    cleared = await tg_client.patch(f"{OPERATOR}/bindings/{binding.id}", json={"delivery_url": ""}, headers=desk_admin(django))
    assert cleared.status_code == 200, cleared.text
    assert await _delivery_count(session_factory) == 1
    failing_since, last_error, held = await _delivery_status(session_factory, binding.id)
    assert failing_since is not None and (last_error, held) == ("HTTP 500", 1)
    assert cleared.json()["telegram"]["bot_username"] == BOT_USERNAME


async def test_deleting_a_connected_desk_removes_our_webhook_only(tg_client, uow_factory, django, telegram):
    admin = desk_admin(django)
    ours, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    assert (await tg_client.delete(f"{OPERATOR}/bindings/{ours.id}", headers=admin)).status_code == 204
    assert telegram.methods.count("deleteWebhook") == 1
    assert telegram.webhooks[BOT_TOKEN] == ""

    elsewhere, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    telegram.webhooks[BOT_TOKEN] = OTHER_HOOK
    assert (await tg_client.delete(f"{OPERATOR}/bindings/{elsewhere.id}", headers=admin)).status_code == 204
    assert telegram.methods.count("deleteWebhook") == 1
    assert telegram.webhooks[BOT_TOKEN] == OTHER_HOOK


async def test_deleting_a_connected_desk_succeeds_while_telegram_is_down(tg_client, uow_factory, django, telegram):
    admin = desk_admin(django)
    binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    for method in ("getWebhookInfo", "deleteWebhook"):
        telegram.respond[method] = _raise(httpx.ConnectError)
    assert (await tg_client.delete(f"{OPERATOR}/bindings/{binding.id}", headers=admin)).status_code == 204
    assert (await tg_client.get(f"{OPERATOR}/bindings/{binding.id}", headers=admin)).status_code == 404


# ---- access, audit and secrets -------------------------------------------------------------------

async def test_the_telegram_routes_need_chats_update_and_stay_in_the_org(tg_client, uow_factory, django, telegram):
    binding = await _desk(tg_client, uow_factory, django)
    django.users["watcher"] = {"active": True, "user_id": 5, "email": "e@x", "scopes": [], "org_ids": [1, 2], "is_superadmin": False}
    django.permissions[("watcher", 1)] = {"chats": ["read"]}
    django.permissions[("watcher", 2)] = {"chats": ["read", "update"]}
    watcher = {"Authorization": "Bearer watcher", "X-Organization-Id": "1"}
    outsider = {"Authorization": "Bearer watcher", "X-Organization-Id": "2"}
    for call in (connect, disconnect):
        forbidden = await call(tg_client, django, binding, headers=watcher)
        assert (forbidden.status_code, first_error(forbidden)["code"]) == (403, "forbidden"), call.__name__
        hidden = await call(tg_client, django, binding, headers=outsider)
        assert (hidden.status_code, first_error(hidden)["code"]) == (404, "not_found"), call.__name__
    unknown = await tg_client.post(f"{OPERATOR}/bindings/{new_id()}/telegram", json={"secret_id": django.add_secret(BOT_TOKEN)}, headers=owner_headers(django))
    assert (unknown.status_code, first_error(unknown)["code"]) == (404, "not_found")
    assert telegram.requests == []
    assert await _shown(tg_client, django, binding) is None


async def test_connect_replace_and_disconnect_are_each_recorded_once_without_token_or_secret(tg_client, uow_factory, django, telegram):
    binding = await _desk(tg_client, uow_factory, django)
    django.user_actions.clear()
    assert (await connect(tg_client, django, binding)).status_code == 200
    first_secret = telegram.secret
    telegram.webhooks[BOT_TOKEN] = OTHER_HOOK
    assert (await connect(tg_client, django, binding)).status_code == 409  # refused: nothing changed
    assert (await connect(tg_client, django, binding, replace_webhook=True)).status_code == 200
    second_secret = telegram.secret
    assert (await disconnect(tg_client, django, binding)).status_code == 204
    assert [(record["action"], record["target_type"], record["target_id"]) for record in django.user_actions] == [("updated", "desk", str(binding.id))] * 3
    recorded = json.dumps(django.user_actions)
    for value in (BOT_TOKEN, first_secret, second_secret):
        assert value not in recorded


async def test_neither_the_token_nor_its_sealed_value_reaches_a_log_record(tg_client, uow_factory, django, telegram, caplog):
    records: list[str] = []
    sink_id = logger.add(records.append, level="DEBUG", format="{message} {exception}")
    # httpx logs every request line, URL included, at INFO.
    caplog.set_level(logging.INFO)
    try:
        binding = await _desk(tg_client, uow_factory, django)
        assert (await connect(tg_client, django, binding)).status_code == 200
        assert (await disconnect(tg_client, django, binding)).status_code == 204
        # Telegram's own description may carry anything; it is neither logged nor returned.
        telegram.respond["getMe"] = lambda request: telegram_error(401, "Unauthorized: description-marker")
        rejected = await connect(tg_client, django, binding)
        telegram.respond["getMe"] = _raise(httpx.ReadTimeout)
        assert (await connect(tg_client, django, binding)).status_code == 502
        # Neither is what EpicStaff handed over and the chat could not use.
        assert (await connect(tg_client, django, binding, "not-a-bot-token-marker")).status_code == 400
        unopenable = seal(BOT_TOKEN, "another-deployments-transport-key")
        django.respond_sealed_value = _answer(200, json={"value": unopenable})
        assert (await connect(tg_client, django, binding)).status_code == 503
    finally:
        logger.remove(sink_id)
    logged = records + [record.getMessage() for record in caplog.records]
    for value in (BOT_TOKEN, "not-a-bot-token-marker", unopenable, *django.sealed_values):
        assert [record for record in logged if value in record] == []
    assert [record for record in logged if "description-marker" in record] == []
    assert "description-marker" not in rejected.text



# ---- a desk changed while Telegram answered ------------------------------------------------------

async def _until_one_waits_on_a_lock(session_factory, timeout: float = 5.0) -> None:
    """Wait until a session of this test database waits on a lock; fail after `timeout` seconds."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        async with session_factory() as session:
            waiting = await session.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"))
        if waiting:
            return
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("no request waits on a lock")
        await asyncio.sleep(0.02)


async def _execute(session_factory, sql: str, **params) -> None:
    async with session_factory() as session:
        await session.execute(text(sql), params)
        await session.commit()


async def _desk_deleted(session_factory, binding, other):
    await _execute(session_factory, "DELETE FROM binding WHERE id = :id", id=binding.id)


async def _bot_key_added(session_factory, binding, other):
    await _execute(session_factory, "UPDATE binding SET bot_key_encrypted = 'a-key' WHERE id = :id", id=binding.id)


TAKE_THE_BOT = (
    "UPDATE binding SET telegram_bot_id = :bot_id, telegram_token_encrypted = 'a-token', telegram_secret_hash = 'a-hash', "
    "telegram_bot_username = 'desk_bot', telegram_connected_at = now() WHERE id = :id"
)


async def _bot_taken(session_factory, binding, other):
    await _execute(session_factory, TAKE_THE_BOT, id=other.id, bot_id=BOT_ID)


@pytest.mark.parametrize(("change", "cleanup", "status", "code"), [
    (_desk_deleted, "ours", 404, "not_found"),
    (_bot_key_added, "ours", 409, "bot_api_enabled"),
    (_bot_taken, "ours", 409, "telegram_bot_in_use"),
    (_bot_taken, "set elsewhere", 409, "telegram_bot_in_use"),
    (_bot_taken, "telegram down", 409, "telegram_bot_in_use"),
], ids=["desk deleted", "bot key added", "bot taken", "bot taken, webhook set elsewhere since", "bot taken, telegram down for the cleanup"])
async def test_a_desk_changed_while_telegram_set_its_webhook_gets_the_webhook_removed_when_it_is_still_the_desks(tg_client, uow_factory, session_factory, django, telegram, change, cleanup, status, code):
    binding = await _desk(tg_client, uow_factory, django)
    other = await _desk(tg_client, uow_factory, django)

    async def set_webhook_then_change_the_desk(request):
        telegram.webhooks[BOT_TOKEN] = json.loads(request.content)["url"]
        await change(session_factory, binding, other)
        if cleanup == "set elsewhere":
            telegram.webhooks[BOT_TOKEN] = OTHER_HOOK
        elif cleanup == "telegram down":
            telegram.respond["getWebhookInfo"] = _raise(httpx.ConnectError)
            telegram.respond["deleteWebhook"] = _raise(httpx.ConnectError)
        return telegram_ok(True)

    telegram.respond["setWebhook"] = set_webhook_then_change_the_desk
    response = await connect(tg_client, django, binding)
    assert (response.status_code, first_error(response)["code"]) == (status, code), response.text
    expected_webhook = {"ours": "", "set elsewhere": OTHER_HOOK, "telegram down": webhook_url(binding.id)}[cleanup]
    assert telegram.webhooks[BOT_TOKEN] == expected_webhook
    if change is not _desk_deleted:
        assert await _shown(tg_client, django, binding) is None


async def test_a_store_failing_in_the_database_is_a_500_that_removes_the_webhook_just_set(tg_client, uow_factory, session_factory, django, telegram):
    # A writer that bypasses the bot's lock stores the bot after the store's check and before its
    # write: only the unique index refuses it, and the store fails as a database error.
    binding = await _desk(tg_client, uow_factory, django)
    holder = await _desk(tg_client, uow_factory, django, name="Alpha desk")
    clash: list[asyncio.Task] = []

    async def set_webhook_while_another_writer_takes_the_bot(request):
        telegram.webhooks[BOT_TOKEN] = json.loads(request.content)["url"]
        writer = session_factory()
        await writer.execute(text(TAKE_THE_BOT), {"id": holder.id, "bot_id": BOT_ID})

        async def commit_once_the_store_waits():
            try:
                await _until_one_waits_on_a_lock(session_factory)
                await writer.commit()
            finally:
                await writer.close()

        clash.append(asyncio.create_task(commit_once_the_store_waits()))
        return telegram_ok(True)

    telegram.respond["setWebhook"] = set_webhook_while_another_writer_takes_the_bot
    response = await connect(tg_client, django, binding)
    await asyncio.wait_for(clash[0], 5)
    assert response.status_code == 500, response.text
    # The webhook would post to a desk that does not take it.
    assert telegram.webhooks[BOT_TOKEN] == ""
    assert await _shown(tg_client, django, binding) is None
    assert BOT_TOKEN not in await _stored_row(session_factory, binding.id)


SAME_BOT_NEW_TOKEN = "111:ZZq1Wm5Ne8Rb3Tc6Yv9Ux2Iz7Ok4Pl0AsDf"


@pytest.mark.parametrize(("token", "pending_after"), [
    # The same bot's chats: what waits to go out still reaches them.
    (SAME_BOT_NEW_TOKEN, 1),
    # The old bot's chats are not the new bot's: its replies are dropped.
    (OTHER_BOT_TOKEN, 0),
], ids=["the same bot with a new token", "another bot"])
async def test_reconnecting_clears_the_old_connections_push_status_and_hold(tg_client, uow_factory, session_factory, django, telegram, token, pending_after):
    telegram.bots[SAME_BOT_NEW_TOKEN] = telegram.bots[BOT_TOKEN]
    binding = await _failing_telegram_desk(tg_client, uow_factory, session_factory, django, telegram)
    response = await connect(tg_client, django, binding, token)
    assert response.status_code == 200, response.text
    assert await _delivery_status(session_factory, binding.id) == (None, "", 0)
    assert await _delivery_count(session_factory) == pending_after


# ---- a reconnect whose answer from Telegram is lost ----------------------------------------------

async def test_a_same_bot_reconnect_whose_answer_is_lost_takes_the_bots_first_update_with_the_new_secret(tg_client, uow_factory, session_factory, django, telegram):
    binding, old_secret = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    token_before = json.loads(await _stored_row(session_factory, binding.id))["telegram_token_encrypted"]
    new_secret = await reconnect_answer_lost(tg_client, django, binding, telegram)
    # Nothing of the reconnect is stored but its secret, as pending.
    assert await secret_hashes(session_factory, binding.id) == (stored_form(old_secret), stored_form(new_secret))
    assert json.loads(await _stored_row(session_factory, binding.id))["telegram_token_encrypted"] == token_before
    assert (await _shown(tg_client, django, binding))["bot_username"] == BOT_USERNAME
    # Until Telegram presents the new secret, the old one is still the desk's.
    assert (await post_update(tg_client, binding.id, old_secret, message_update(42, "before"))).status_code == 200
    assert await secret_hashes(session_factory, binding.id) == (stored_form(old_secret), stored_form(new_secret))
    # Telegram took the webhook: its update with the new secret is admitted and makes it the desk's.
    assert (await post_update(tg_client, binding.id, new_secret, message_update(42, "after"))).status_code == 200
    assert await secret_hashes(session_factory, binding.id) == (stored_form(new_secret), None)
    stale = await post_update(tg_client, binding.id, old_secret, message_update(42, "stale"))
    assert (stale.status_code, first_error(stale)["code"]) == (401, "invalid_telegram_secret")
    assert (await post_update(tg_client, binding.id, new_secret, message_update(42, "again"))).status_code == 200
    # Promoted, it is no longer pending: the next reconnect registers a fresh secret.
    assert (await connect(tg_client, django, binding)).status_code == 200
    assert telegram.secret not in (old_secret, new_secret)


@pytest.mark.parametrize("refusal", [
    lambda request: telegram_error(429, "Too Many Requests", retry_after=5),
    lambda request: telegram_error(500, "Internal Server Error"),
], ids=["429", "500"])
async def test_a_reconnect_retried_after_a_lost_answer_sends_the_same_secret_so_a_refused_retry_leaves_the_bot_admitted(tg_client, uow_factory, session_factory, django, telegram, refusal):
    binding, old_secret = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    lost_secret = await reconnect_answer_lost(tg_client, django, binding, telegram)
    pending_before = (await secret_hashes(session_factory, binding.id), await pending_secret_encrypted(session_factory, binding.id))
    telegram.respond["setWebhook"] = refusal
    retried = await connect(tg_client, django, binding)
    assert (retried.status_code, first_error(retried)["code"]) == (502, "telegram_unavailable"), retried.text
    # Telegram may hold the lost reconnect's secret: the retry asks for that same one and records no other.
    assert telegram.secret == lost_secret
    assert (await secret_hashes(session_factory, binding.id), await pending_secret_encrypted(session_factory, binding.id)) == pending_before
    # Telegram kept the lost reconnect's webhook: its updates are admitted and make the secret the desk's.
    assert (await post_update(tg_client, binding.id, lost_secret, message_update(42, "hi"))).status_code == 200
    assert await secret_hashes(session_factory, binding.id) == (stored_form(lost_secret), None)
    stale = await post_update(tg_client, binding.id, old_secret, message_update(42, "stale"))
    assert (stale.status_code, first_error(stale)["code"]) == (401, "invalid_telegram_secret")


async def test_a_reconnect_retried_after_a_lost_answer_stores_the_same_secret(tg_client, uow_factory, session_factory, django, telegram):
    binding, old_secret = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    lost_secret = await reconnect_answer_lost(tg_client, django, binding, telegram)
    assert (await connect(tg_client, django, binding)).status_code == 200
    assert telegram.secret == lost_secret
    assert await secret_hashes(session_factory, binding.id) == (stored_form(lost_secret), None)
    assert await pending_secret_encrypted(session_factory, binding.id) is None
    assert (await post_update(tg_client, binding.id, lost_secret, message_update(42, "hi"))).status_code == 200
    stale = await post_update(tg_client, binding.id, old_secret, message_update(42, "stale"))
    assert (stale.status_code, first_error(stale)["code"]) == (401, "invalid_telegram_secret")


async def test_a_pending_secret_that_no_longer_decrypts_is_replaced_by_a_new_one_and_never_logged(settings, tg_client, uow_factory, session_factory, django, telegram):
    binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    lost_secret = await reconnect_answer_lost(tg_client, django, binding, telegram)
    # Encrypted under a key the chat no longer has, as after CHAT_ENCRYPTION_KEY was replaced.
    foreign = FernetCipher("another-chat-encryption-key-456789").encrypt(lost_secret)
    await _execute(session_factory, "UPDATE binding SET telegram_pending_secret_encrypted = :foreign WHERE id = :id", foreign=foreign, id=binding.id)
    records: list[str] = []
    sink_id = logger.add(records.append, level="DEBUG", format="{message} {exception}")
    telegram.respond["setWebhook"] = lambda request: telegram_error(500, "Internal Server Error")
    try:
        retried = await connect(tg_client, django, binding)
    finally:
        logger.remove(sink_id)
    assert retried.status_code == 502, retried.text
    new_secret = telegram.secret
    assert new_secret != lost_secret
    # The new secret is the pending one now, its hash and its ciphertext.
    assert (await secret_hashes(session_factory, binding.id))[1] == stored_form(new_secret)
    assert FernetCipher(settings.CHAT_ENCRYPTION_KEY).decrypt(await pending_secret_encrypted(session_factory, binding.id)) == new_secret
    assert [record for record in records if lost_secret in record or new_secret in record] == []


async def test_switching_to_another_bot_never_sends_the_old_bots_pending_secret(tg_client, uow_factory, session_factory, django, telegram):
    binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    lost_secret = await reconnect_answer_lost(tg_client, django, binding, telegram)
    assert (await connect(tg_client, django, binding, OTHER_BOT_TOKEN)).status_code == 200
    switched_secret = telegram.secret
    assert switched_secret != lost_secret
    assert await secret_hashes(session_factory, binding.id) == (stored_form(switched_secret), None)
    assert await pending_secret_encrypted(session_factory, binding.id) is None


@pytest.mark.parametrize("connected_to", [None, OTHER_BOT_TOKEN], ids=["first connect", "switching bots"])
async def test_a_connect_of_another_bot_whose_answer_is_lost_leaves_no_pending_secret(tg_client, uow_factory, session_factory, django, telegram, connected_to):
    # Not the desk's bot: the stored token cannot reach that bot's chats, so its updates stay out.
    if connected_to is None:
        binding = await _desk(tg_client, uow_factory, django)
    else:
        binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram, token=connected_to)
    stored_before = await secret_hashes(session_factory, binding.id)
    new_secret = await reconnect_answer_lost(tg_client, django, binding, telegram)
    assert await secret_hashes(session_factory, binding.id) == stored_before
    assert stored_before[1] is None
    refused = await post_update(tg_client, binding.id, new_secret, message_update(42, "hi"))
    assert (refused.status_code, first_error(refused)["code"]) == (401, "invalid_telegram_secret")


async def test_disconnect_drops_a_pending_secret(tg_client, uow_factory, session_factory, django, telegram):
    binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    new_secret = await reconnect_answer_lost(tg_client, django, binding, telegram)
    assert (await disconnect(tg_client, django, binding)).status_code == 204
    assert await secret_hashes(session_factory, binding.id) == (None, None)
    assert await pending_secret_encrypted(session_factory, binding.id) is None
    refused = await post_update(tg_client, binding.id, new_secret, message_update(42, "hi"))
    assert (refused.status_code, first_error(refused)["code"]) == (401, "invalid_telegram_secret")


@contextlib.asynccontextmanager
async def _store_refused_by_the_database(session_factory):
    """Every write of a desk's Telegram token fails in the database until the block ends."""
    await _execute(session_factory, (
        "CREATE FUNCTION test_refuse_telegram_store() RETURNS trigger LANGUAGE plpgsql AS "
        "$$ BEGIN RAISE EXCEPTION 'store refused by the test'; END $$"
    ))
    await _execute(session_factory, (
        "CREATE TRIGGER test_refuse_telegram_store BEFORE UPDATE OF telegram_token_encrypted ON binding "
        "FOR EACH ROW EXECUTE FUNCTION test_refuse_telegram_store()"
    ))
    try:
        yield
    finally:
        await _execute(session_factory, "DROP TRIGGER IF EXISTS test_refuse_telegram_store ON binding")
        await _execute(session_factory, "DROP FUNCTION IF EXISTS test_refuse_telegram_store()")


async def test_a_same_bot_reconnect_whose_store_fails_in_the_database_keeps_its_webhook_for_the_pending_secret(tg_client, uow_factory, session_factory, django, telegram):
    binding, old_secret = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    telegram.requests.clear()
    async with _store_refused_by_the_database(session_factory):
        response = await connect(tg_client, django, binding)
    assert response.status_code == 500, response.text
    new_secret = telegram.secret
    # Telegram now sends the new secret; removing the webhook would cut the bot off the desk.
    assert "deleteWebhook" not in telegram.methods
    assert telegram.webhooks[BOT_TOKEN] == webhook_url(binding.id)
    assert (await post_update(tg_client, binding.id, new_secret, message_update(42, "hi"))).status_code == 200
    stale = await post_update(tg_client, binding.id, old_secret, message_update(42, "hi"))
    assert (stale.status_code, first_error(stale)["code"]) == (401, "invalid_telegram_secret")


async def test_a_same_bot_reconnect_of_a_desk_deleted_meanwhile_removes_the_webhook_just_set(tg_client, uow_factory, session_factory, django, telegram):
    binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)

    async def set_webhook_then_delete_the_desk(request):
        telegram.webhooks[BOT_TOKEN] = json.loads(request.content)["url"]
        await _desk_deleted(session_factory, binding, None)
        return telegram_ok(True)

    telegram.respond["setWebhook"] = set_webhook_then_delete_the_desk
    response = await connect(tg_client, django, binding)
    assert (response.status_code, first_error(response)["code"]) == (404, "not_found"), response.text
    assert telegram.webhooks[BOT_TOKEN] == ""


# ---- one Telegram change of a desk at a time -----------------------------------------------------

# Seconds: a refusal comes at once; a request waiting for the lock would not answer before the
# lock's holder lets it go, which these tests do only after the answer.
NO_WAIT = 3


@contextlib.asynccontextmanager
async def _change_in_progress(session_factory, space: int, key: str):
    """Another request's Telegram change running: its transaction holds the lock until the block ends."""
    async with session_factory() as session:
        await session.execute(text("SELECT pg_advisory_xact_lock(CAST(:space AS integer), hashtext(:key))"), {"space": space, "key": key})
        try:
            yield
        finally:
            await session.rollback()


def _desk_busy(session_factory, binding_id):
    return _change_in_progress(session_factory, TELEGRAM_DESK_LOCK_SPACE, str(binding_id))


def _bot_busy(session_factory, bot_id: int = BOT_ID):
    return _change_in_progress(session_factory, TELEGRAM_BOT_LOCK_SPACE, str(bot_id))


def _refused_as_busy(response) -> None:
    assert (response.status_code, first_error(response)["code"]) == (409, "telegram_change_in_progress"), response.text


async def _connect_as(client, binding, headers):
    # The desk is looked up before the secret, so any id does.
    return await client.post(f"{OPERATOR}/bindings/{binding.id}/telegram", json={"secret_id": 1}, headers=headers)


async def _disconnect_as(client, binding, headers):
    return await client.delete(f"{OPERATOR}/bindings/{binding.id}/telegram", headers=headers)


async def _delete_as(client, binding, headers):
    return await client.delete(f"{OPERATOR}/bindings/{binding.id}", headers=headers)


async def test_a_connect_while_a_telegram_change_of_the_desk_runs_is_refused_at_once(tg_client, uow_factory, session_factory, django, telegram):
    binding = await _desk(tg_client, uow_factory, django)
    async with _desk_busy(session_factory, binding.id):
        response = await asyncio.wait_for(connect(tg_client, django, binding), NO_WAIT)
    _refused_as_busy(response)
    assert telegram.requests == []
    assert await _shown(tg_client, django, binding) is None
    # Once the other change is over, the desk connects.
    assert (await connect(tg_client, django, binding)).status_code == 200


async def test_a_connect_while_another_desks_connect_of_the_bot_runs_is_refused_after_checking_the_token(tg_client, uow_factory, session_factory, django, telegram):
    binding = await _desk(tg_client, uow_factory, django)
    async with _bot_busy(session_factory):
        response = await asyncio.wait_for(connect(tg_client, django, binding), NO_WAIT)
    _refused_as_busy(response)
    # The token is checked; the bot's webhook is neither read nor set.
    assert telegram.methods == ["getMe"]
    assert BOT_TOKEN not in telegram.webhooks
    assert await _shown(tg_client, django, binding) is None


@pytest.mark.parametrize(("request_change", "connected", "busy"), [
    (_disconnect_as, True, _desk_busy),
    (_disconnect_as, False, _desk_busy),
    (_delete_as, True, _desk_busy),
    (_delete_as, False, _desk_busy),
], ids=["disconnect", "disconnect, not connected", "delete", "delete, not connected"])
async def test_a_disconnect_or_delete_while_a_telegram_change_runs_is_refused_and_changes_nothing(tg_client, uow_factory, session_factory, django, telegram, request_change, connected, busy):
    if connected:
        binding, secret = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    else:
        binding = await _desk(tg_client, uow_factory, django)
    telegram.requests.clear()
    django.user_actions.clear()
    async with busy(session_factory, binding.id):
        response = await asyncio.wait_for(request_change(tg_client, binding, desk_admin(django)), NO_WAIT)
    _refused_as_busy(response)
    assert telegram.requests == []
    assert django.user_actions == []
    # The desk is still there, connected as it was.
    shown = await _shown(tg_client, django, binding)
    if connected:
        assert shown["bot_username"] == BOT_USERNAME
        assert telegram.webhooks[BOT_TOKEN] == webhook_url(binding.id)
        assert (await post_update(tg_client, binding.id, secret, message_update(42, "hi"))).status_code == 200
    else:
        assert shown is None


async def test_deleting_a_connected_desk_goes_ahead_while_its_bot_is_being_connected_to_another_desk(tg_client, uow_factory, session_factory, django, telegram):
    # The desk holds the bot until its delete commits, so the other connect cannot take the bot
    # meanwhile; the delete need not wait for it.
    binding, _ = await add_telegram_desk(tg_client, uow_factory, django, telegram)
    telegram.requests.clear()
    django.user_actions.clear()
    admin = desk_admin(django)
    async with _bot_busy(session_factory):
        response = await asyncio.wait_for(_delete_as(tg_client, binding, admin), NO_WAIT)
    assert response.status_code == 204, response.text
    assert (await tg_client.get(f"{OPERATOR}/bindings/{binding.id}", headers=admin)).status_code == 404
    assert telegram.methods == ["getWebhookInfo", "deleteWebhook"]
    assert telegram.webhooks[BOT_TOKEN] == ""
    assert [(record["action"], record["target_type"], record["target_id"]) for record in django.user_actions] == [("deleted", "desk", str(binding.id))]


@pytest.mark.parametrize("request_change", [_connect_as, _disconnect_as, _delete_as], ids=["connect", "disconnect", "delete"])
async def test_an_unknown_or_another_orgs_desk_is_404_even_while_its_lock_is_held(tg_client, uow_factory, session_factory, django, telegram, request_change):
    # A 409 would tell the caller that another org's desk exists and is being changed.
    other_orgs = await _desk(tg_client, uow_factory, django, org_id=2)
    unknown = SimpleNamespace(id=new_id(), org_id=1)
    for desk in (other_orgs, unknown):
        async with _desk_busy(session_factory, desk.id):
            response = await asyncio.wait_for(request_change(tg_client, desk, desk_admin(django)), NO_WAIT)
        assert (response.status_code, first_error(response)["code"]) == (404, "not_found"), response.text
    assert telegram.requests == []
    assert await _shown(tg_client, django, other_orgs) is None


async def test_a_token_or_address_that_cannot_connect_is_refused_for_what_it_is_while_a_change_of_the_desk_runs(settings, session_factory, uow_factory, django, redis_client, telegram):
    async with telegram_app(settings, django, redis_client, telegram) as client:
        binding = await _desk(client, uow_factory, django)
        async with _desk_busy(session_factory, binding.id):
            bad_token = await asyncio.wait_for(connect(client, django, binding, "abc"), NO_WAIT)
        unknown_with_bad_token = await connect(client, django, SimpleNamespace(id=new_id(), org_id=1), "abc")
    async with telegram_app(settings, django, redis_client, telegram, base_url="http://localhost") as insecure_client:
        async with _desk_busy(session_factory, binding.id):
            insecure = await asyncio.wait_for(connect(insecure_client, django, binding), NO_WAIT)
    assert (bad_token.status_code, first_error(bad_token)["code"], first_error(bad_token)["attr"]) == (400, "validation_error", "secret_id")
    assert (unknown_with_bad_token.status_code, first_error(unknown_with_bad_token)["code"]) == (404, "not_found")
    assert (insecure.status_code, first_error(insecure)["code"]) == (409, "telegram_needs_https")
    assert telegram.requests == []
