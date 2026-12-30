"""The bot API: a customer's own bot posts each user's message to the desk with the desk's bot key."""

import asyncio
from contextlib import asynccontextmanager
from uuid import UUID

import httpx
import pytest
from application.orchestrators.conversation import ConversationOrchestrator
from application.orchestrators.lifecycle import LifecycleTimers
from application.orchestrators.reconcile import Reconciler
from bootstrap.di import conversations as build_conversations
from common.humanize import Rate
from common.utils import new_id, utcnow
from infrastructure.database.unit_of_work import SQLAlchemyUnitOfWork
from litestar.testing import AsyncTestClient
from main import create_app
from sqlalchemy import text
from tests.bot_api import add_bot_desk, bot_headers, end_url, finish_run, messages_url, post_message, signed_callback
from tests.errors import error_items, first_error
from tests.factories import make_conversation

ACCEPTED_KEYS = {"conversation_id", "message_id", "state"}


async def _conversation(uow_factory, conversation_id):
    async with uow_factory() as uow:
        return await uow.conversations.get(UUID(str(conversation_id)))


async def _messages(uow_factory, conversation_id) -> list[tuple[str, str]]:
    async with uow_factory() as uow:
        page = await uow.messages.page(UUID(str(conversation_id)), None, 50)
    return [(message.role.value, message.content) for message in page]


async def _scalar(session_factory, sql: str, **params):
    async with session_factory() as session:
        return await session.scalar(text(sql), params)


def _history(run: dict) -> list[tuple[str, str]]:
    return [(item["role"], item["content"]) for item in run["variables"]["chat_history"]]


# ---- conversations: one per desk, channel and user ---------------------------------------------

async def test_a_first_message_opens_a_signed_bot_conversation_and_runs_the_flow(client, uow_factory, django):
    binding, key = await add_bot_desk(client, uow_factory, django)
    response = await post_message(client, binding, key, "tg-42", "hi")
    assert response.status_code == 202, response.text
    body = response.json()
    assert set(body) == ACCEPTED_KEYS and body["state"] == "processing"
    stored = await _conversation(uow_factory, body["conversation_id"])
    assert (stored.channel, stored.subject, stored.is_signed) == ("bot", "tg-42", True)
    [run] = django.started_runs
    assert (run["variables"]["chat_user_id"], run["variables"]["user_message"]) == ("tg-42", "hi")


async def test_the_next_message_reuses_the_conversation_and_carries_its_history(client, uow_factory, django):
    binding, key = await add_bot_desk(client, uow_factory, django)
    first = (await post_message(client, binding, key, "tg-42", "hi")).json()
    assert await finish_run(client, uow_factory, first["conversation_id"], {"reply": "Hello there"}) == {"result": "applied"}
    second = await post_message(client, binding, key, "tg-42", "and more")
    assert second.status_code == 202, second.text
    assert (second.json()["conversation_id"], second.json()["state"]) == (first["conversation_id"], "processing")
    assert _history(django.started_runs[-1]) == [("user", "hi"), ("assistant", "Hello there")]


async def test_a_widget_subject_and_a_bot_user_with_the_same_value_get_separate_conversations(client, uow_factory, django):
    binding, key = await add_bot_desk(client, uow_factory, django)
    widget = make_conversation(binding, subject="u1", is_signed=True)
    async with uow_factory() as uow:
        await uow.conversations.add(widget)
        await uow.commit()
    response = await post_message(client, binding, key, "u1", "hi")
    assert response.status_code == 202, response.text
    conversation_id = response.json()["conversation_id"]
    assert conversation_id != str(widget.id)
    assert (await _conversation(uow_factory, conversation_id)).channel == "bot"
    assert (await _conversation(uow_factory, widget.id)).channel == "widget"


async def test_two_simultaneous_first_messages_join_one_conversation(client, uow_factory, session_factory, django):
    binding, key = await add_bot_desk(client, uow_factory, django)
    first, second = await asyncio.wait_for(
        asyncio.gather(post_message(client, binding, key, "tg-7", "one"), post_message(client, binding, key, "tg-7", "two")), timeout=10,
    )
    assert (first.status_code, second.status_code) == (202, 202), (first.text, second.text)
    assert first.json()["conversation_id"] == second.json()["conversation_id"]
    assert sorted([first.json()["state"], second.json()["state"]]) == ["processing", "queued"]
    assert await _scalar(session_factory, "SELECT count(*) FROM conversation WHERE subject = 'tg-7'") == 1


# ---- the bot key and the desk's gates ----------------------------------------------------------

async def test_every_missing_or_wrong_key_gets_the_same_401_and_starts_nothing(client, uow_factory, session_factory, django):
    binding, key = await add_bot_desk(client, uow_factory, django)
    _, other_key = await add_bot_desk(client, uow_factory, django)
    keyless, _ = await add_bot_desk(client, uow_factory, django, with_key=False)
    body = {"chat_user_id": "tg-42", "content": "hi"}
    refusals = {
        "no Authorization": await client.post(messages_url(binding.id), json=body),
        "a wrong key": await client.post(messages_url(binding.id), json=body, headers={"Authorization": "Bearer cbk_wrong"}),
        "another desk's key": await client.post(messages_url(binding.id), json=body, headers=bot_headers(other_key)),
        "an unknown desk": await client.post(messages_url(new_id()), json=body, headers=bot_headers(key)),
        "a desk with no key": await client.post(messages_url(keyless.id), json=body, headers=bot_headers(key)),
    }
    for name, response in refusals.items():
        assert (response.status_code, first_error(response)["code"]) == (401, "invalid_bot_key"), name
    assert len({response.content for response in refusals.values()}) == 1  # nothing tells the cases apart
    assert django.started_runs == []
    assert await _scalar(session_factory, "SELECT count(*) FROM conversation") == 0


async def test_a_stored_key_no_configured_encryption_key_decrypts_gets_the_same_401(client, settings, uow_factory, django, redis_client):
    binding, key = await add_bot_desk(client, uow_factory, django)
    wrong_key = await client.post(messages_url(binding.id), json={"chat_user_id": "tg-42", "content": "hi"}, headers={"Authorization": "Bearer cbk_wrong"})
    # Restarted with another encryption key: the stored bot key no longer decrypts.
    replaced = settings.model_copy(update={"CHAT_ENCRYPTION_KEY": "an-unrelated-encryption-key-0123"})
    async with AsyncTestClient(app=create_app(replaced, django_transport=django.transport, redis_client=redis_client, run_delivery_loop=False)) as restarted:
        refused = await post_message(restarted, binding, key, "tg-42", "hi")
    assert (refused.status_code, first_error(refused)["code"]) == (401, "invalid_bot_key")
    assert refused.content == wrong_key.content
    assert django.started_runs == []


def _padded(size: int) -> dict:
    """An object whose compact JSON is exactly `size` bytes."""
    return {"k": "x" * (size - len('{"k":""}'))}


@pytest.mark.parametrize(("body", "field"), [
    ({"content": "hi"}, "chat_user_id"),
    ({"chat_user_id": "", "content": "hi"}, "chat_user_id"),
    ({"chat_user_id": "x" * 256, "content": "hi"}, "chat_user_id"),
    ({"chat_user_id": "tg\x00-42", "content": "hi"}, "chat_user_id"),
    ({"chat_user_id": "tg-42", "action": _padded(262_145)}, "action"),
    ({"chat_user_id": "tg-42", "content": "hi", "chat_extra_data": _padded(8193)}, "chat_extra_data"),
], ids=["missing", "empty", "256 characters", "NUL", "action over the limit", "chat_extra_data over the limit"])
async def test_an_unusable_user_id_or_an_oversized_object_is_400_naming_it(client, uow_factory, session_factory, django, body, field):
    binding, key = await add_bot_desk(client, uow_factory, django)
    response = await client.post(messages_url(binding.id), json=body, headers=bot_headers(key))
    assert (response.status_code, first_error(response)["code"]) == (400, "validation_error"), response.text
    assert field in [item["attr"] for item in error_items(response)]
    assert django.started_runs == []
    assert await _scalar(session_factory, "SELECT count(*) FROM message") == 0


@pytest.mark.parametrize("content", ["", "x" * 21], ids=["empty without an action", "longer than the desk allows"])
async def test_empty_or_too_long_content_is_413(client, uow_factory, django, content):
    binding, key = await add_bot_desk(client, uow_factory, django, max_message_length=20)
    response = await post_message(client, binding, key, "tg-42", content)
    assert (response.status_code, first_error(response)["code"]) == (413, "message_too_long")
    assert django.started_runs == []


@pytest.mark.parametrize(("desk", "status", "code"), [
    ({"is_active": False}, 410, "binding_inactive"),
    ({"broken_reason": "Django answered 404 for the flow."}, 503, "binding_broken"),
], ids=["paused", "broken"])
async def test_a_paused_or_broken_desk_refuses_messages_and_ends(client, uow_factory, django, desk, status, code):
    binding, key = await add_bot_desk(client, uow_factory, django, **desk)
    sent = await post_message(client, binding, key, "tg-42", "hi")
    ended = await client.post(end_url(binding.id), json={"chat_user_id": "tg-42"}, headers=bot_headers(key))
    for response in (sent, ended):
        assert (response.status_code, first_error(response)["code"]) == (status, code)
    assert django.started_runs == []


# ---- the queue: messages while a run is in flight ----------------------------------------------

async def _queued_twice(client, binding, key):
    """tg-42 sent "one" (its run is in flight), then "two" and "three". Returns the conversation id."""
    first = await post_message(client, binding, key, "tg-42", "one")
    assert first.json()["state"] == "processing", first.text
    conversation_id = first.json()["conversation_id"]
    for content in ("two", "three"):
        queued = await post_message(client, binding, key, "tg-42", content)
        assert queued.status_code == 202, queued.text
        assert (queued.json()["conversation_id"], queued.json()["state"]) == (conversation_id, "queued")
    return conversation_id


async def test_messages_while_a_run_is_in_flight_are_stored_and_queued_not_refused(client, uow_factory, django):
    binding, key = await add_bot_desk(client, uow_factory, django)
    conversation_id = await _queued_twice(client, binding, key)
    assert await _messages(uow_factory, conversation_id) == [("user", "one"), ("user", "two"), ("user", "three")]
    assert len(django.started_runs) == 1
    assert (await _conversation(uow_factory, conversation_id)).queued_since is not None


async def test_the_queue_runs_once_for_the_latest_message_when_the_run_finishes(client, uow_factory, django):
    binding, key = await add_bot_desk(client, uow_factory, django)
    conversation_id = await _queued_twice(client, binding, key)
    assert await finish_run(client, uow_factory, conversation_id, {"reply": "Answer one"}) == {"result": "applied"}
    assert len(django.started_runs) == 2
    follow_up = django.started_runs[-1]["variables"]
    assert follow_up["user_message"] == "three"
    history = [(item["role"], item["content"]) for item in follow_up["chat_history"]]
    assert ("user", "two") in history and ("assistant", "Answer one") in history
    assert ("user", "three") not in history
    assert (await _conversation(uow_factory, conversation_id)).queued_since is None


async def test_a_hand_off_from_the_result_leaves_the_queued_messages_to_the_operator(client, uow_factory, django):
    binding, key = await add_bot_desk(client, uow_factory, django)
    first = (await post_message(client, binding, key, "tg-42", "one")).json()
    assert (await post_message(client, binding, key, "tg-42", "two")).json()["state"] == "queued"
    await finish_run(client, uow_factory, first["conversation_id"], {"reply": "Let me get someone", "request_human": True})
    assert len(django.started_runs) == 1
    stored = await _conversation(uow_factory, first["conversation_id"])
    assert (stored.mode.value, stored.queued_since) == ("awaiting_human", None)
    assert ("user", "two") in await _messages(uow_factory, first["conversation_id"])


async def _set_desk(session_factory, binding_id, sql: str) -> None:
    async with session_factory() as session:
        await session.execute(text(f"UPDATE binding SET {sql} WHERE id = :id"), {"id": binding_id})
        await session.commit()


# A run that ends well proves the flow works and heals a broken desk, so the broken case's run fails;
# without hand-offs, or the failed run would hand the conversation to a person, which clears the queue too.
@pytest.mark.parametrize(("desk_change", "run_status"), [
    ("is_active = false", "end"),
    ("broken_reason = 'Django answered 404 for the flow.'", "error"),
], ids=["paused", "broken"])
async def test_a_queue_on_a_desk_paused_or_broken_meanwhile_starts_no_run_and_keeps_its_messages(client, uow_factory, session_factory, django, desk_change, run_status):
    binding, key = await add_bot_desk(client, uow_factory, django, handoff_enabled=False)
    conversation_id = await _queued_twice(client, binding, key)
    await _set_desk(session_factory, binding.id, desk_change)
    assert await finish_run(client, uow_factory, conversation_id, {"reply": "Answer one"}, status=run_status) == {"result": "applied"}
    assert len(django.started_runs) == 1
    stored = await _conversation(uow_factory, conversation_id)
    assert (stored.queued_since, stored.run_state.value, stored.mode.value) == (None, "idle", "bot")
    assert (await _messages(uow_factory, conversation_id))[:3] == [("user", "one"), ("user", "two"), ("user", "three")]


def _remove_the_flow(django):
    django.graphs.pop(5)


def _fail_run_session(django):
    django.run_session_response = (500, {"detail": "boom"})


@pytest.mark.parametrize("refuse", [_remove_the_flow, _fail_run_session], ids=["404: the flow is gone", "500"])
async def test_a_follow_up_run_django_refuses_posts_a_notice_and_is_not_retried(client, uow_factory, django, refuse):
    binding, key = await add_bot_desk(client, uow_factory, django)
    conversation_id = await _queued_twice(client, binding, key)
    refuse(django)
    # The callback that frees the slot is still answered as applied: the refusal is the chat's to settle.
    assert await finish_run(client, uow_factory, conversation_id, {"reply": "Answer one"}) == {"result": "applied"}
    assert len(django.started_runs) == 2  # the first run and the one refused follow-up, no retry
    stored = await _conversation(uow_factory, conversation_id)
    assert (stored.queued_since, stored.run_state.value, stored.active_run_id) == (None, "idle", None)
    messages = await _messages(uow_factory, conversation_id)
    assert messages[:4] == [("user", "one"), ("user", "two"), ("user", "three"), ("assistant", "Answer one")]
    assert [role for role, _ in messages[4:]] == ["system"]


async def test_the_callback_is_answered_before_the_queued_run_starts(client, uow_factory, django):
    # Django's callback must not wait on Django's own run-session call for the follow-up run.
    binding, key = await add_bot_desk(client, uow_factory, django)
    conversation_id = await _queued_twice(client, binding, key)
    url, body, headers = await signed_callback(uow_factory, conversation_id, {"reply": "Answer one"})
    runs_when_answered = []

    async def app(scope, receive, send):
        async def send_and_count(message):
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                runs_when_answered.append(len(django.started_runs))

        await client.app(scope, receive, send_and_count)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver.local") as django_caller:
        response = await django_caller.post(url, content=body, headers=headers)
    assert (response.status_code, response.json()) == (200, {"result": "applied"})
    assert runs_when_answered == [1]  # only the run whose result this is
    assert len(django.started_runs) == 2
    assert django.started_runs[-1]["variables"]["user_message"] == "three"


def _reconciler(client) -> Reconciler:
    """A reconcile pass over the app's database and Django, as the loop runs it."""
    state = client.app.state

    def uow_factory():
        return SQLAlchemyUnitOfWork(state.session_factory)

    return Reconciler(
        uow_factory, conversations=build_conversations(state), flows=state.django, timers=LifecycleTimers(uow_factory, fanout=state.fanout),
        stale_after_seconds=300, unconfirmed_start_release_seconds=60, run_timeout_seconds=1800, retention_seconds=7 * 86400,
        visitor_token_idle_seconds=30 * 86400,
    )


async def test_a_queued_run_that_fails_to_start_after_the_callback_is_left_to_the_reconciler(client, uow_factory, django, monkeypatch):
    binding, key = await add_bot_desk(client, uow_factory, django)
    conversation_id = await _queued_twice(client, binding, key)

    async def database_gone(self, conversation_id):
        raise ConnectionError("the database went away")

    with monkeypatch.context() as patched:
        patched.setattr(ConversationOrchestrator, "start_queued_run", database_gone)
        # The result is committed: Django is told so, and does not retry.
        assert await finish_run(client, uow_factory, conversation_id, {"reply": "Answer one"}) == {"result": "applied"}
    stored = await _conversation(uow_factory, conversation_id)
    assert (len(django.started_runs), stored.run_state.value) == (1, "idle")
    assert stored.queued_since is not None

    await _reconciler(client).run_once(utcnow())
    assert len(django.started_runs) == 2
    assert django.started_runs[-1]["variables"]["user_message"] == "three"
    assert (await _conversation(uow_factory, conversation_id)).queued_since is None


# ---- limits and pushes ---------------------------------------------------------------------------

async def test_only_the_per_conversation_limit_applies(client, settings, uow_factory, django, redis_client, frozen_rate_window):
    binding, key = await add_bot_desk(client, uow_factory, django, messages_per_minute=2)
    # Every bot call comes from the bot's one address: per-IP limits would starve its users.
    limited = settings.model_copy(update={"CHAT_IP_MESSAGE_RATE": Rate(1, 60), "CHAT_IP_CONVERSATION_RATE": Rate(1, 3600)})
    async with AsyncTestClient(app=create_app(limited, django_transport=django.transport, redis_client=redis_client, run_delivery_loop=False)) as bot:
        one = await post_message(bot, binding, key, "tg-1", "a")
        other = await post_message(bot, binding, key, "tg-2", "b")
        assert (one.status_code, other.status_code) == (202, 202), (one.text, other.text)
        await finish_run(bot, uow_factory, one.json()["conversation_id"])
        again = await post_message(bot, binding, key, "tg-1", "c")
        assert again.status_code == 202, again.text
        await finish_run(bot, uow_factory, one.json()["conversation_id"])
        third = await post_message(bot, binding, key, "tg-1", "d")
    assert (third.status_code, first_error(third)["code"]) == (429, "rate_limited")
    retry_after = first_error(third)["context"]["retry_after"]
    assert retry_after >= 1
    # Also the standard header, which HTTP clients and bot libraries wait on by themselves.
    assert third.headers["Retry-After"] == str(retry_after)


async def test_a_desk_with_a_key_and_no_delivery_url_answers_and_pushes_nothing(client, uow_factory, session_factory, django):
    binding, key = await add_bot_desk(client, uow_factory, django, delivery_url="")
    sent = await post_message(client, binding, key, "tg-42", "hi")
    assert sent.status_code == 202, sent.text
    assert await finish_run(client, uow_factory, sent.json()["conversation_id"], {"reply": "Hello"}) == {"result": "applied"}
    assert ("assistant", "Hello") in await _messages(uow_factory, sent.json()["conversation_id"])
    assert await _scalar(session_factory, "SELECT count(*) FROM delivery") == 0


# ---- the user starts over ------------------------------------------------------------------------

async def test_ending_closes_the_users_conversation_in_any_mode_and_is_idempotent(client, uow_factory, django):
    binding, key = await add_bot_desk(client, uow_factory, django)
    held = make_conversation(binding, subject="tg-42", mode="human", is_signed=True, channel="bot")
    async with uow_factory() as uow:
        await uow.conversations.add(held)
        await uow.commit()
    url, headers = end_url(binding.id), bot_headers(key)
    ended = await client.post(url, json={"chat_user_id": "tg-42"}, headers=headers)
    assert (ended.status_code, ended.json()) == (200, {"conversation_id": str(held.id)})
    stored = await _conversation(uow_factory, held.id)
    assert (stored.status.value, stored.close_reason.value) == ("closed", "ended")
    again = await client.post(url, json={"chat_user_id": "tg-42"}, headers=headers)
    assert (again.status_code, again.json()) == (200, {"conversation_id": None})
    fresh = await post_message(client, binding, key, "tg-42", "hello again")
    assert fresh.status_code == 202, fresh.text
    assert fresh.json()["conversation_id"] != str(held.id)


# ---- allowed senders -----------------------------------------------------------------------------

@asynccontextmanager
async def _from_proxy(client):
    """Calls that reach the app from 10.0.0.2, a trusted proxy, so X-Forwarded-For names the caller."""
    transport = httpx.ASGITransport(app=client.app, client=("10.0.0.2", 50000))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver.local") as proxied:
        yield proxied


@pytest.mark.parametrize("allowed_caller", ["203.0.113.9", "::ffff:203.0.113.9"], ids=["IPv4", "IPv4-mapped IPv6"])
async def test_a_sender_list_refuses_other_addresses_after_the_key(client, uow_factory, session_factory, django, allowed_caller):
    binding, key = await add_bot_desk(client, uow_factory, django, bot_source_mode="list", bot_allowed_source_cidrs=["203.0.113.0/24"])
    url = messages_url(binding.id)
    async with _from_proxy(client) as proxied:
        allowed = await proxied.post(url, json={"chat_user_id": "tg-1", "content": "hi"}, headers={**bot_headers(key), "X-Forwarded-For": allowed_caller})
        outside = await proxied.post(url, json={"chat_user_id": "tg-2", "content": "hi"}, headers={**bot_headers(key), "X-Forwarded-For": "198.51.100.1"})
        outside_wrong_key = await proxied.post(url, json={"chat_user_id": "tg-2", "content": "hi"}, headers={"Authorization": "Bearer cbk_wrong", "X-Forwarded-For": "198.51.100.1"})
    assert allowed.status_code == 202, allowed.text
    assert (outside.status_code, first_error(outside)["code"]) == (403, "sender_not_allowed")
    assert (outside_wrong_key.status_code, first_error(outside_wrong_key)["code"]) == (401, "invalid_bot_key")
    assert await _scalar(session_factory, "SELECT count(*) FROM conversation WHERE subject = 'tg-2'") == 0
    assert len(django.started_runs) == 1
