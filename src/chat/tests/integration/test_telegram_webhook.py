"""Telegram's updates to a connected desk: who may post them, and what each kind becomes."""

import contextlib
import re
from uuid import UUID

import pytest
from common.utils import new_id, utcnow
from domain.enums import Role
from domain.models import Message
from infrastructure.crypto.cipher import FernetCipher
from loguru import logger
from sqlalchemy import text
from tests.bot_api import add_bot_desk, finish_run
from tests.errors import first_error
from tests.factories import make_conversation
from tests.telegram_api import (
    FakeTelegram,
    add_telegram_desk,
    callback_update,
    connect,
    message_update,
    open_conversation_id,
    pending_secret_encrypted,
    post_update,
    reconnect_answer_lost,
    secret_hashes,
    stored_form,
    telegram_app,
    telegram_error,
    telegram_turn,
)

BUTTONS = [{"type": "button", "text": "Yes", "action": "sendAction"}]
OUTSIDE_TELEGRAM = "198.51.100.1"
BODY_MARKER = "update-body-marker"


@pytest.fixture
def telegram():
    return FakeTelegram()


@pytest.fixture
async def tg_client(settings, session_factory, django, redis_client, telegram):
    async with telegram_app(settings, django, redis_client, telegram) as client:
        yield client


@pytest.fixture
async def desk(tg_client, uow_factory, django, telegram):
    """A desk connected to the bot: (binding, webhook secret)."""
    return await add_telegram_desk(tg_client, uow_factory, django, telegram)


async def _count(session_factory, table: str) -> int:
    async with session_factory() as session:
        return await session.scalar(text(f"SELECT count(*) FROM {table}"))


async def _messages(uow_factory, conversation_id) -> list[Message]:
    async with uow_factory() as uow:
        return await uow.messages.page(UUID(str(conversation_id)), None, 50)


async def _conversation(uow_factory, conversation_id):
    async with uow_factory() as uow:
        return await uow.conversations.get(UUID(str(conversation_id)))


async def _set_desk(session_factory, binding_id, sql: str) -> None:
    async with session_factory() as session:
        await session.execute(text(f"UPDATE binding SET {sql} WHERE id = :id"), {"id": binding_id})
        await session.commit()


@contextlib.contextmanager
def _warnings():
    """The text of every WARNING-or-worse log record written inside the block."""
    records: list[str] = []
    sink_id = logger.add(records.append, level="WARNING", format="{message} {exception}")
    try:
        yield records
    finally:
        logger.remove(sink_id)


# ---- the guard -----------------------------------------------------------------------------------

async def test_every_unknown_or_wrong_secret_gets_the_same_401_and_stores_nothing(tg_client, uow_factory, session_factory, django, telegram, desk):
    binding, secret = desk
    unconnected, _ = await add_bot_desk(tg_client, uow_factory, django, with_key=False)
    update = message_update(42, "hi")
    with _warnings() as warnings:
        refusals = [
            await post_update(tg_client, binding.id, None, update),
            await post_update(tg_client, binding.id, "wrong-" + secret, update),
            await post_update(tg_client, new_id(), secret, update),
            await post_update(tg_client, unconnected.id, secret, update),
            # The secret is checked before the sender's address.
            await post_update(tg_client, binding.id, "wrong-" + secret, update, sender=OUTSIDE_TELEGRAM),
            await post_update(tg_client, binding.id, None, update, sender=OUTSIDE_TELEGRAM),
        ]
    # A caller without the secret cannot write to the log.
    assert warnings == []
    for refused in refusals:
        assert (refused.status_code, first_error(refused)["code"]) == (401, "invalid_telegram_secret")
    assert len({refused.content for refused in refusals}) == 1
    assert await _count(session_factory, "conversation") == 0
    assert django.started_runs == []


async def test_the_right_secret_from_outside_telegrams_networks_is_403_and_logged_once(tg_client, session_factory, django, desk):
    binding, secret = desk
    with _warnings() as warnings:
        refused = await post_update(tg_client, binding.id, secret, message_update(42, BODY_MARKER), sender=OUTSIDE_TELEGRAM)
    assert (refused.status_code, first_error(refused)["code"]) == (403, "sender_not_allowed")
    # One warning tells the operator which desk refused which address (a proxy not trusted yet),
    # and carries neither the secret nor the update.
    assert len(warnings) == 1
    assert str(binding.id) in warnings[0] and OUTSIDE_TELEGRAM in warnings[0]
    assert secret not in warnings[0] and BODY_MARKER not in warnings[0]
    assert await _count(session_factory, "conversation") == 0
    assert django.started_runs == []


@pytest.mark.parametrize("sender", ["149.154.167.5", "91.108.6.1"], ids=["149.154.160.0/20", "91.108.4.0/22"])
async def test_the_right_secret_from_telegram_is_taken(tg_client, session_factory, desk, sender):
    binding, secret = desk
    response = await post_update(tg_client, binding.id, secret, message_update(42, "hi"), sender=sender)
    assert (response.status_code, response.json()) == (200, {})
    assert await _count(session_factory, "conversation") == 1


async def test_a_pending_secret_from_outside_telegrams_networks_is_403_and_stays_pending(tg_client, session_factory, django, telegram, desk):
    binding, old_secret = desk
    new_secret = await reconnect_answer_lost(tg_client, django, binding, telegram)
    refused = await post_update(tg_client, binding.id, new_secret, message_update(42, "hi"), sender=OUTSIDE_TELEGRAM)
    assert (refused.status_code, first_error(refused)["code"]) == (403, "sender_not_allowed")
    # Not Telegram: the desk's secret stays the old one.
    assert await secret_hashes(session_factory, binding.id) == (stored_form(old_secret), stored_form(new_secret))
    assert (await post_update(tg_client, binding.id, old_secret, message_update(42, "hi"))).status_code == 200


async def test_a_late_promotion_of_a_replaced_pending_secret_leaves_the_newer_pending_one(tg_client, uow_factory, session_factory, django, telegram, desk):
    # The gate read pending secret P1, then a reconnect replaced it with P2 (P1 no longer decrypts,
    # so it cannot be reused) and Telegram's answer was an error, so P2 stays pending. The gate's
    # late promotion of P1 must change nothing: neither bring P1 in nor drop P2.
    binding, current_secret = desk
    replaced_secret = await reconnect_answer_lost(tg_client, django, binding, telegram)
    # Encrypted under a key the chat no longer has, as after CHAT_ENCRYPTION_KEY was replaced.
    foreign = FernetCipher("another-chat-encryption-key-456789").encrypt(replaced_secret)
    await _set_desk(session_factory, binding.id, f"telegram_pending_secret_encrypted = '{foreign}'")
    telegram.respond["setWebhook"] = lambda request: telegram_error(500, "Internal Server Error")
    assert (await connect(tg_client, django, binding)).status_code == 502
    newer_secret = telegram.secret
    assert newer_secret not in (replaced_secret, current_secret)
    newer_encrypted = await pending_secret_encrypted(session_factory, binding.id)
    async with uow_factory() as uow:
        await uow.bindings.promote_telegram_pending_secret(binding.id, stored_form(replaced_secret))
        await uow.commit()
    assert await secret_hashes(session_factory, binding.id) == (stored_form(current_secret), stored_form(newer_secret))
    assert await pending_secret_encrypted(session_factory, binding.id) == newer_encrypted


async def test_a_body_that_is_not_json_is_answered_200_and_stores_nothing(tg_client, session_factory, django, desk):
    # Any non-2xx makes Telegram re-send the update and hold the bot's later ones behind it.
    binding, secret = desk
    response = await post_update(tg_client, binding.id, secret, b'{"update_id": 1, "message": ')
    assert (response.status_code, response.json()) == (200, {})
    assert await _count(session_factory, "conversation") == 0
    assert django.started_runs == []


# ---- messages ------------------------------------------------------------------------------------

async def test_a_text_message_opens_a_signed_bot_conversation_for_the_chat_and_runs_the_flow(tg_client, uow_factory, session_factory, django, desk):
    binding, secret = desk
    response = await post_update(tg_client, binding.id, secret, message_update(42, "hi"))
    assert (response.status_code, response.json()) == (200, {})
    conversation_id = await open_conversation_id(session_factory, binding.id, 42)
    stored = await _conversation(uow_factory, conversation_id)
    assert (stored.channel, stored.subject, stored.is_signed, stored.chat_extra_data) == ("bot", "42", True, None)
    [run] = django.started_runs
    assert (run["variables"]["chat_user_id"], run["variables"]["user_message"]) == ("42", "hi")


async def test_messages_while_a_run_is_in_flight_are_stored_and_wait_for_it(tg_client, uow_factory, session_factory, django, desk):
    binding, secret = desk
    for content in ("one", "two", "three"):
        response = await post_update(tg_client, binding.id, secret, message_update(42, content))
        assert response.status_code == 200, response.text
    conversation_id = await open_conversation_id(session_factory, binding.id, 42)
    assert [(message.role, message.content) for message in await _messages(uow_factory, conversation_id)] == [
        (Role.USER, "one"), (Role.USER, "two"), (Role.USER, "three"),
    ]
    assert len(django.started_runs) == 1


@pytest.mark.parametrize(("update", "stored"), [
    (message_update(42, None, photo=[{"file_id": "p1", "file_unique_id": "u1", "width": 90, "height": 90}], caption="look"), "look"),
    (message_update(42, None, document={"file_id": "d1", "file_unique_id": "u2"}, caption="the invoice"), "the invoice"),
    (message_update(42, None, sticker={"file_id": "s1", "file_unique_id": "u3", "type": "regular", "width": 512, "height": 512}), None),
    (message_update(42, None, voice={"file_id": "v1", "file_unique_id": "u4", "duration": 3}), None),
    (message_update(42, "hi all", chat_type="group"), None),
    (message_update(42, "hi channel", chat_type="supergroup"), None),
    (message_update(42, "fixed typo", kind="edited_message"), None),
], ids=["photo with a caption", "file with a caption", "sticker", "voice without a caption", "group", "supergroup", "an edit"])
async def test_a_caption_stands_in_for_text_and_everything_else_is_ignored(tg_client, uow_factory, session_factory, django, desk, update, stored):
    binding, secret = desk
    response = await post_update(tg_client, binding.id, secret, update)
    assert (response.status_code, response.json()) == (200, {})
    if stored is None:
        assert await _count(session_factory, "conversation") == 0
        assert django.started_runs == []
        return
    conversation_id = await open_conversation_id(session_factory, binding.id, 42)
    assert [(message.role, message.content) for message in await _messages(uow_factory, conversation_id)] == [(Role.USER, stored)]
    assert django.started_runs[0]["variables"]["user_message"] == stored


async def _held_conversation(uow_factory, binding):
    """Chat 42's open bot conversation, taken over by an operator."""
    held = make_conversation(binding, subject="42", mode="human", is_signed=True, channel="bot")
    async with uow_factory() as uow:
        await uow.conversations.add(held)
        await uow.commit()
    return held


@pytest.mark.parametrize("content", ["/start", "/start campaign-7", "/startx"], ids=["start", "start with a payload", "a command beginning with start"])
async def test_start_is_a_plain_message_to_the_open_conversation(tg_client, uow_factory, session_factory, django, telegram, desk, content):
    # Starting over is the bridge's business: /start neither ends the chat's conversation nor opens another.
    binding, secret = desk
    held = await _held_conversation(uow_factory, binding)
    telegram.requests.clear()
    response = await post_update(tg_client, binding.id, secret, message_update(42, content))
    assert (response.status_code, response.json()) == (200, {})
    still_open = await _conversation(uow_factory, held.id)
    assert (still_open.status.value, still_open.close_reason) == ("open", None)
    assert await open_conversation_id(session_factory, binding.id, 42) == held.id
    assert await _count(session_factory, "conversation") == 1
    assert [(message.role, message.content) for message in await _messages(uow_factory, held.id)] == [(Role.USER, content)]
    assert django.started_runs == []  # an operator holds it
    assert telegram.requests == []


async def _latest_assistant(uow_factory, conversation_id) -> Message:
    return [message for message in await _messages(uow_factory, conversation_id) if message.role == Role.ASSISTANT][-1]


# ---- refusals ------------------------------------------------------------------------------------

@pytest.mark.parametrize(("desk_change", "content"), [
    ("is_active = false", "hi"),
    ("broken_reason = 'Django answered 404 for the flow.'", "hi"),
    ("max_message_length = 20", "x" * 21),
], ids=["paused", "broken", "too long"])
async def test_a_message_the_desk_refuses_is_dropped_and_still_answered_200(tg_client, session_factory, django, telegram, desk, desk_change, content):
    binding, secret = desk
    await _set_desk(session_factory, binding.id, desk_change)
    response = await post_update(tg_client, binding.id, secret, message_update(42, content))
    # Only the rate limit is told to the user.
    assert (response.status_code, response.json()) == (200, {})
    assert django.started_runs == []
    assert await _count(session_factory, "message") == 0
    assert telegram.calls("sendMessage") == []


RATE_LIMITED_NOTICE = re.compile(r"Too many messages\. Try again in ([0-9]+) s\.")


def _seconds_to_wait(notice: str) -> int:
    match = RATE_LIMITED_NOTICE.fullmatch(notice)
    assert match is not None, notice
    return int(match.group(1))


async def test_every_message_and_tap_over_the_rate_limit_is_told_to_wait_in_the_webhook_answer_and_not_stored(tg_client, uow_factory, session_factory, django, telegram, desk, frozen_rate_window):
    binding, secret = desk
    await _set_desk(session_factory, binding.id, "messages_per_minute = 1")
    conversation_id = await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, {"reply": "Pick one", "actions": BUTTONS}, content="one")
    reply = await _latest_assistant(uow_factory, conversation_id)
    telegram.requests.clear()
    messages = [
        await post_update(tg_client, binding.id, secret, message_update(42, "two")),
        await post_update(tg_client, binding.id, secret, message_update(42, "three")),
    ]
    tap = await post_update(tg_client, binding.id, secret, callback_update(42, f"a:{reply.id.hex}:0", query_id="cbq-5"))
    # Each refused update is answered in the webhook's own reply, every time: no memory of having told it already.
    for response in messages:
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("application/json")  # Telegram executes only a JSON reply
        body = response.json()
        assert set(body) == {"method", "chat_id", "text"}  # plain text: no parse_mode
        assert (body["method"], str(body["chat_id"])) == ("sendMessage", "42")
        assert 1 <= _seconds_to_wait(body["text"]) <= 60  # seconds left of the conversation's one-minute window
    assert tap.status_code == 200, tap.text
    assert tap.headers["content-type"].startswith("application/json")
    body = tap.json()
    assert (body["method"], body["callback_query_id"]) == ("answerCallbackQuery", "cbq-5")
    assert 1 <= _seconds_to_wait(body["text"]) <= 60
    # The bot never calls Telegram itself for it.
    assert telegram.calls("sendMessage") == []
    assert [message.content for message in await _messages(uow_factory, conversation_id) if message.role == Role.USER] == ["one"]
    assert len(django.started_runs) == 1


# ---- buttons -------------------------------------------------------------------------------------

@pytest.mark.parametrize(("actions", "content", "action"), [
    (BUTTONS, "Yes", {"type": "button", "action": "sendAction", "text": "Yes"}),
    (
        [{"type": "button", "text": "Buy", "action": "sendButtonTextWithParams", "params": {"sku": "A-1"}}],
        "Buy",
        {"type": "button", "action": "sendButtonTextWithParams", "text": "Buy", "params": {"sku": "A-1"}},
    ),
    ([{"type": "prompt", "text": "Tell me more"}], "Tell me more", None),
], ids=["button", "button with params", "prompt"])
async def test_a_tap_on_the_latest_replys_button_is_the_users_answer(tg_client, uow_factory, session_factory, django, telegram, desk, actions, content, action):
    binding, secret = desk
    conversation_id = await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, {"reply": "Pick one", "actions": actions})
    reply = await _latest_assistant(uow_factory, conversation_id)
    telegram.requests.clear()
    response = await post_update(tg_client, binding.id, secret, callback_update(42, f"a:{reply.id.hex}:0", query_id="cbq-7"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["method"], body["callback_query_id"]) == ("answerCallbackQuery", "cbq-7")
    assert "text" not in body
    answer = (await _messages(uow_factory, conversation_id))[-1]
    assert (answer.role, answer.content, answer.action) == (Role.USER, content, action)
    run = django.started_runs[-1]["variables"]
    assert (run["user_message"], run["action"]) == (content, action)
    assert telegram.requests == []


async def _another_desks_reply(uow_factory, django, client) -> Message:
    """A reply with BUTTONS in chat 42's conversation on another desk."""
    other, _ = await add_bot_desk(client, uow_factory, django, with_key=False)
    conversation = make_conversation(other, subject="42", is_signed=True, channel="bot")
    reply = Message(id=new_id(), conversation_id=conversation.id, role=Role.ASSISTANT, content="Pick one", actions=BUTTONS, session_id=None, created_at=utcnow(), author_user_id=None)
    async with uow_factory() as uow:
        await uow.conversations.add(conversation)
        await uow.messages.add(reply)
        await uow.commit()
    return reply


@pytest.mark.parametrize("case", ["an older reply", "another chat", "another desk", "after a hand-off", "a malformed tap", "no such button"])
async def test_a_tap_that_is_not_on_this_chats_latest_bot_reply_stores_nothing(tg_client, uow_factory, session_factory, django, telegram, desk, case):
    binding, secret = desk
    conversation_id = await telegram_turn(
        tg_client, uow_factory, session_factory, binding, secret, 42,
        {"reply": "Pick one", "actions": BUTTONS, "request_human": case == "after a hand-off"},
    )
    reply = await _latest_assistant(uow_factory, conversation_id)
    chat_id, data = 42, f"a:{reply.id.hex}:0"
    if case == "an older reply":
        await post_update(tg_client, binding.id, secret, message_update(42, "again"))
        await finish_run(tg_client, uow_factory, conversation_id, {"reply": "Pick again", "actions": BUTTONS})
    elif case == "another chat":
        chat_id = 43
    elif case == "another desk":
        data = f"a:{(await _another_desks_reply(uow_factory, django, tg_client)).id.hex}:0"
    elif case == "a malformed tap":
        data = "a:not-a-message:0"
    elif case == "no such button":
        data = f"a:{reply.id.hex}:5"
    messages_before, runs_before = await _count(session_factory, "message"), len(django.started_runs)
    response = await post_update(tg_client, binding.id, secret, callback_update(chat_id, data, query_id="cbq-9"))
    assert response.status_code == 200, response.text
    assert await _count(session_factory, "message") == messages_before
    assert len(django.started_runs) == runs_before
    # A tap on a message the chat knows is told why nothing happened; for an unreadable one the 200 is enough.
    if case not in ("a malformed tap", "no such button"):
        body = response.json()
        assert (body["method"], body["callback_query_id"]) == ("answerCallbackQuery", "cbq-9")
        assert body["text"]  # tells the user the button no longer works



@pytest.mark.parametrize("message", ["Pick one", ["Pick one"], 7], ids=["a string", "a list", "a number"])
async def test_a_tap_whose_message_is_no_object_is_answered_200_and_stores_nothing(tg_client, session_factory, django, desk, message):
    binding, secret = desk
    update = callback_update(42, "a:" + "0" * 32 + ":0")
    update["callback_query"]["message"] = message
    response = await post_update(tg_client, binding.id, secret, update)
    assert (response.status_code, response.json()) == (200, {})
    assert await _count(session_factory, "conversation") == 0
    assert await _count(session_factory, "message") == 0
    assert django.started_runs == []
