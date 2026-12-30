"""What a Telegram desk sends its users: which events go out, how a message is rendered for
Telegram, and how each answer of Telegram settles the push."""

import asyncio
import itertools
from datetime import timedelta

import httpx
import pytest
from common.utils import utcnow
from sqlalchemy import text
from tests.bot_api import desk_admin, finish_run
from tests.telegram_api import (
    OPERATOR,
    FakeTelegram,
    add_telegram_desk,
    connect,
    disconnect,
    callback_update,
    message_update,
    post_update,
    telegram_app,
    telegram_error,
    telegram_ok,
    telegram_turn,
)

REPLY = {"reply": "Hello"}
REPLY_AND_HAND_OFF = {"reply": "Let me get someone", "request_human": True}
BUTTONS = [{"type": "button", "text": "Yes", "action": "sendAction"}]
# Past the longest backoff: every failed row is due again.
PAST_BACKOFF = timedelta(seconds=601)
# Telegram's limit on one message's text, in UTF-16 code units.
TEXT_LIMIT = 4096
# The desk's operator name (tests.factories.make_binding): what an operator without an alias shows.
OPERATOR_NAME = "Support"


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


async def _pass(client, now=None) -> int:
    return await client.app.state.deliverer.run_once(now or utcnow())


async def _rows(session_factory) -> list[dict]:
    async with session_factory() as session:
        result = await session.execute(text("SELECT seq, type, attempts, next_attempt_at FROM delivery ORDER BY seq"))
        return [dict(row._mapping) for row in result]


async def _drain(client, session_factory, passes=20) -> None:
    for _ in range(passes):
        if not await _rows(session_factory):
            return
        await _pass(client, utcnow() + PAST_BACKOFF)
    raise AssertionError("rows still pending")


async def _desk_status(session_factory, binding_id):
    async with session_factory() as session:
        row = (await session.execute(text("SELECT delivery_failing_since, delivery_last_error FROM binding WHERE id = :id"), {"id": binding_id})).one()
        held = await session.scalar(text("SELECT count(*) FROM delivery_backoff WHERE binding_id = :id"), {"id": binding_id})
    return row[0], row[1], held


def _sent(telegram) -> list[dict]:
    return telegram.calls("sendMessage")


def _keyboard(body: dict) -> list[list[dict]]:
    return body.get("reply_markup", {}).get("inline_keyboard", [])


def _buttons(body: dict) -> list[dict]:
    return [button for row in _keyboard(body) for button in row]


def _utf16_units(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


async def _latest_assistant_id(uow_factory, conversation_id):
    async with uow_factory() as uow:
        page = await uow.messages.page(conversation_id, None, 50)
    return [message for message in page if message.role.value == "assistant"][-1].id


async def _handed_over_with_operator_reply(client, uow_factory, session_factory, django, binding, secret, content="Hi, Mike here"):
    """Chat 42's bot reply hands it to an operator, who answers: two pushes in one conversation."""
    conversation_id = await telegram_turn(client, uow_factory, session_factory, binding, secret, 42, REPLY_AND_HAND_OFF)
    admin, url = desk_admin(django), f"{OPERATOR}/conversations/{conversation_id}"
    assert (await client.post(f"{url}/claim", json={}, headers=admin)).status_code == 200
    assert (await client.post(f"{url}/messages", json={"content": content}, headers=admin)).status_code == 201
    return conversation_id


# ---- which events become rows --------------------------------------------------------------------

async def test_a_telegram_desk_pushes_its_messages_and_no_other_event(tg_client, uow_factory, session_factory, django, telegram, desk):
    binding, secret = desk
    admin = desk_admin(django)
    conversation_id = await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, REPLY)
    # A failed run: a system notice, and the conversation handed to a person.
    assert (await post_update(tg_client, binding.id, secret, message_update(42, "help"))).status_code == 200
    assert await finish_run(tg_client, uow_factory, conversation_id, {"reply": "unused"}, status="error") == {"result": "applied"}
    url = f"{OPERATOR}/conversations/{conversation_id}"
    assert (await tg_client.post(f"{url}/claim", json={}, headers=admin)).status_code == 200
    assert (await tg_client.post(f"{url}/messages", json={"content": "Hi, Mike here"}, headers=admin)).status_code == 201
    assert (await post_update(tg_client, binding.id, secret, message_update(42, "thanks"))).status_code == 200
    assert (await tg_client.post(f"{url}/close", json={}, headers=admin)).status_code == 200

    assert [row["type"] for row in await _rows(session_factory)] == ["message.created"] * 3
    async with uow_factory() as uow:
        [notice] = [message.content for message in await uow.messages.page(conversation_id, None, 50) if message.role.value == "system"]
    await _drain(tg_client, session_factory)
    texts = [body["text"] for body in _sent(telegram)]
    # Only the operator's message is signed with a name.
    assert texts == ["Hello", notice, f"{OPERATOR_NAME}:\nHi, Mike here"]


# ---- rendering -----------------------------------------------------------------------------------

async def test_a_message_goes_out_as_plain_text_to_the_chat_and_an_operators_under_their_name(tg_client, uow_factory, session_factory, django, telegram, desk):
    binding, secret = desk
    await _handed_over_with_operator_reply(tg_client, uow_factory, session_factory, django, binding, secret, content="Hello *there*")
    await _drain(tg_client, session_factory)
    bot_reply, operator_reply = _sent(telegram)
    for body, expected in ((bot_reply, "Let me get someone"), (operator_reply, f"{OPERATOR_NAME}:\nHello *there*")):
        assert (str(body["chat_id"]), body["text"]) == ("42", expected)
        assert "parse_mode" not in body and "reply_markup" not in body


async def test_buttons_and_links_become_an_inline_keyboard_on_the_message(tg_client, uow_factory, session_factory, telegram, desk):
    binding, secret = desk
    actions = [*BUTTONS, {"type": "link", "text": "Docs", "params": {"url": "https://example.com/docs"}}]
    conversation_id = await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, {"reply": "Pick one", "actions": actions})
    message_id = await _latest_assistant_id(uow_factory, conversation_id)
    await _drain(tg_client, session_factory)
    [body] = _sent(telegram)
    assert body["text"] == "Pick one" and "parse_mode" not in body
    assert _buttons(body) == [
        {"text": "Yes", "callback_data": f"a:{message_id.hex}:0"},
        {"text": "Docs", "url": "https://example.com/docs"},
    ]


def _button(label: str, sequence: int | None = None) -> dict:
    item = {"type": "button", "text": label, "action": "sendAction"}
    if sequence is not None:
        item["sequence"] = sequence
    return item


SKIPPED = [
    {"type": "datetimePicker", "text": "When?"},
    {"type": "form", "text": "Your details", "params": {"fields": []}},
    {"type": "table", "text": "Prices", "params": {"rows": []}},
    {"type": "hostAction", "text": "Open the cart", "action": "openCart"},
    {"type": "button", "text": "Navigate", "action": "navigate"},
    {"type": "link", "text": "Run", "params": {"url": "javascript:alert(1)"}},
    {"type": "link", "text": "Relative", "params": {"url": "/docs"}},
]


@pytest.mark.parametrize(("actions", "expected_rows"), [
    ([_button("A", 1), _button("B", 1), _button("C", 2)], [["A", "B"], ["C"]]),
    ([*SKIPPED, _button("OK")], [["OK"]]),
    (SKIPPED, []),
], ids=["a row per sequence", "items Telegram cannot show are left out", "nothing to show"])
async def test_the_keyboard_rows_follow_the_sequence_and_skip_what_telegram_cannot_show(tg_client, uow_factory, session_factory, telegram, desk, actions, expected_rows):
    binding, secret = desk
    await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, {"reply": "Pick one", "actions": actions})
    await _drain(tg_client, session_factory)
    [body] = _sent(telegram)
    assert [[button["text"] for button in row] for row in _keyboard(body)] == expected_rows
    if not expected_rows:
        assert "reply_markup" not in body


async def test_a_keyboard_keeps_to_telegrams_limits(tg_client, uow_factory, session_factory, telegram, desk):
    binding, secret = desk
    wide = [_button(f"W{index}", 1) for index in range(10)]
    tall = [_button(f"T{index}", index + 2) for index in range(120)]
    await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, {"reply": "Pick one", "actions": [*wide, *tall]})
    await _drain(tg_client, session_factory)
    [body] = _sent(telegram)
    rows = _keyboard(body)
    labels = [button["text"] for button in _buttons(body)]
    assert all(len(row) <= 8 for row in rows)
    assert len(labels) == 100
    assert [button["text"] for button in rows[0]] == [f"W{index}" for index in range(8)]
    assert [label for label in labels if label.startswith("T")] == [f"T{index}" for index in range(len([label for label in labels if label.startswith("T")]))]
    assert all(len(button["callback_data"].encode()) <= 64 for button in _buttons(body))


async def test_a_rendered_button_taps_back_to_its_item(tg_client, uow_factory, session_factory, telegram, desk):
    binding, secret = desk
    conversation_id = await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, {"reply": "Pick one", "actions": [*SKIPPED, _button("OK")]})
    await _drain(tg_client, session_factory)
    [button] = _buttons(_sent(telegram)[0])
    response = await post_update(tg_client, binding.id, secret, callback_update(42, button["callback_data"]))
    assert response.status_code == 200, response.text
    async with uow_factory() as uow:
        answer = (await uow.messages.page(conversation_id, None, 50))[-1]
    assert (answer.role.value, answer.content, answer.action) == ("user", "OK", {"type": "button", "action": "sendAction", "text": "OK"})


# 91 distinct lines of 99 characters: 9 099 in all.
LINES = "\n".join(f"line {index:03d} " + "x" * 90 for index in range(91))


@pytest.mark.parametrize(("reply", "whole_lines"), [
    (LINES, True),
    (" ".join(["word"] * 2000), False),
], ids=["at a newline", "at a space"])
async def test_a_long_reply_is_split_between_words_with_the_keyboard_on_the_last_part(tg_client, uow_factory, session_factory, telegram, desk, reply, whole_lines):
    binding, secret = desk
    await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, {"reply": reply, "actions": BUTTONS})
    await _drain(tg_client, session_factory)
    sent = _sent(telegram)
    assert len(sent) == 3
    assert all(_utf16_units(body["text"]) <= TEXT_LIMIT for body in sent)
    # Nothing lost, nothing added, no word cut.
    assert [piece for body in sent for piece in body["text"].split()] == reply.split()
    if whole_lines:
        assert all(len(line) == 99 for body in sent for line in body["text"].strip("\n").split("\n"))
    assert ["reply_markup" in body for body in sent] == [False, False, True]


async def test_a_reply_without_a_break_is_cut_by_utf16_units_never_inside_a_character(tg_client, uow_factory, session_factory, telegram, desk):
    binding, secret = desk
    reply = "\N{GRINNING FACE}" * 3000  # two UTF-16 units each: 6 000 in all
    await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, {"reply": reply})
    await _drain(tg_client, session_factory)
    texts = [body["text"] for body in _sent(telegram)]
    assert len(texts) == 2
    assert all(_utf16_units(part) <= TEXT_LIMIT for part in texts)
    assert "".join(texts) == reply


async def test_a_split_reply_resumes_at_the_part_that_failed(tg_client, uow_factory, session_factory, telegram, desk):
    binding, secret = desk
    await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, {"reply": LINES, "actions": BUTTONS})
    calls = itertools.count(1)

    def second_part_fails(request):
        if next(calls) == 2:
            return telegram_error(500, "Internal Server Error")
        return telegram_ok({"message_id": 1, "date": 0, "chat": {"id": 42, "type": "private"}, "text": "sent"})

    telegram.respond["sendMessage"] = second_part_fails
    now = utcnow()
    await _pass(tg_client, now)
    assert len(_sent(telegram)) == 2
    async with session_factory() as session:
        assert (await session.execute(text("SELECT parts_sent FROM delivery"))).scalars().all() == [1]
    await _pass(tg_client, now + PAST_BACKOFF)
    first, failed, retried, last = (body["text"] for body in _sent(telegram))
    assert retried == failed and first not in (retried, last)
    assert len(_sent(telegram)) == 4 and "reply_markup" in _sent(telegram)[-1]
    assert await _rows(session_factory) == []


# 40 lines of 99 characters and one of 90: 4 090 units, which fit alone but not under the name.
OPERATOR_HEAD = "\n".join(f"line {index:03d} " + "x" * 90 for index in range(40))
OPERATOR_TAIL = "tail " + "y" * 85


async def test_the_operators_name_counts_toward_the_first_parts_limit_and_only_the_first_part_carries_it(tg_client, uow_factory, session_factory, django, telegram, desk):
    binding, secret = desk
    content = OPERATOR_HEAD + "\n" + OPERATOR_TAIL
    await _handed_over_with_operator_reply(tg_client, uow_factory, session_factory, django, binding, secret, content=content)
    await _drain(tg_client, session_factory)
    operator_parts = [body["text"] for body in _sent(telegram)][1:]
    assert operator_parts == [f"{OPERATOR_NAME}:\n" + OPERATOR_HEAD, OPERATOR_TAIL]
    assert all(_utf16_units(part) <= TEXT_LIMIT for part in operator_parts)


async def test_an_operators_message_without_a_break_is_cut_under_the_name_and_resumes_on_the_same_parts(tg_client, uow_factory, session_factory, django, telegram, desk):
    binding, secret = desk
    # One 5 000-character word: no newline or space to break at, inside the first part or after.
    await _handed_over_with_operator_reply(tg_client, uow_factory, session_factory, django, binding, secret, content="z" * 5000)
    calls = itertools.count(1)

    def operators_second_part_fails(request):
        # Call 1 is the bot's reply, 2 and 3 the operator's two parts.
        if next(calls) == 3:
            return telegram_error(500, "Internal Server Error")
        return telegram_ok({"message_id": 1, "date": 0, "chat": {"id": 42, "type": "private"}, "text": "sent"})

    telegram.respond["sendMessage"] = operators_second_part_fails
    await _drain(tg_client, session_factory)
    _, first, failed, retried = (body["text"] for body in _sent(telegram))
    # The name and its line break take 9 of the first part's 4 096 units.
    assert first == f"{OPERATOR_NAME}:\n" + "z" * 4087
    # The retry renders the message again and sends the very part that failed, once.
    assert failed == retried == "z" * 913


# ---- Telegram's answers --------------------------------------------------------------------------

def _first_push_answered(respond):
    """`respond` to the bot's reply ("Let me get someone"); Telegram's normal answer to everything else."""

    def answer(request):
        if b"Let me get someone" in request.content:
            return respond(request)
        return telegram_ok({"message_id": 1, "date": 0, "chat": {"id": 42, "type": "private"}, "text": "sent"})

    return answer


def _raise(error_type):
    def respond(request):
        raise error_type("no answer", request=request)

    return respond


@pytest.mark.parametrize(("respond", "error", "wait"), [
    (lambda request: telegram_error(429, "Too Many Requests", retry_after=30), "HTTP 429", 30),
    (lambda request: telegram_error(500, "Internal Server Error"), "HTTP 500", 0),
    (lambda request: telegram_error(502, "Bad Gateway"), "HTTP 502", 0),
    (_raise(httpx.ReadTimeout), "timeout", 0),
    (_raise(httpx.ConnectError), "connection_error", 0),
    (lambda request: telegram_error(401, "Unauthorized"), "telegram_token_rejected", 0),
    (lambda request: telegram_error(404, "Not Found"), "telegram_token_rejected", 0),
], ids=["429", "500", "502", "timeout", "connection error", "401", "404"])
async def test_a_push_telegram_may_take_later_is_kept_and_marks_the_desk(tg_client, uow_factory, session_factory, django, telegram, desk, respond, error, wait):
    binding, secret = desk
    await _handed_over_with_operator_reply(tg_client, uow_factory, session_factory, django, binding, secret)
    telegram.respond["sendMessage"] = _first_push_answered(respond)
    now = utcnow()
    await _pass(tg_client, now)
    first, behind = await _rows(session_factory)
    assert first["attempts"] == 1 and first["next_attempt_at"] >= now + timedelta(seconds=wait)
    assert behind["attempts"] == 0
    failing_since, last_error, _ = await _desk_status(session_factory, binding.id)
    assert failing_since is not None and last_error == error


@pytest.mark.parametrize("status", [400, 403], ids=["chat not found", "the user blocked the bot"])
async def test_a_push_telegram_refuses_for_one_user_is_dropped_without_marking_the_desk(tg_client, uow_factory, session_factory, django, telegram, desk, status):
    binding, secret = desk
    await _handed_over_with_operator_reply(tg_client, uow_factory, session_factory, django, binding, secret)
    telegram.respond["sendMessage"] = _first_push_answered(lambda request: telegram_error(status, "Forbidden: bot was blocked by the user"))
    await _pass(tg_client)
    assert len(await _rows(session_factory)) == 1
    assert await _desk_status(session_factory, binding.id) == (None, "", 0)
    # The conversation's next push is not held back.
    await _pass(tg_client)
    assert _sent(telegram)[-1]["text"] == f"{OPERATOR_NAME}:\nHi, Mike here"
    assert await _rows(session_factory) == []


# ---- a keyboard Telegram refuses -----------------------------------------------------------------

def _keyboard_refused_then(resend):
    """Telegram refuses (400) a message carrying a keyboard and answers the same text without one with `resend`."""

    def answer(request):
        if b"reply_markup" in request.content:
            return telegram_error(400, "Bad Request: BUTTON_URL_INVALID")
        return resend(request)

    return answer


def _sent_ok(request):
    return telegram_ok({"message_id": 1, "date": 0, "chat": {"id": 42, "type": "private"}, "text": "sent"})


@pytest.mark.parametrize(("resend", "kept", "error"), [
    (_sent_ok, False, ""),
    (lambda request: telegram_error(400, "Bad Request: chat not found"), False, ""),
    (lambda request: telegram_error(429, "Too Many Requests", retry_after=30), True, "HTTP 429"),
    (lambda request: telegram_error(500, "Internal Server Error"), True, "HTTP 500"),
    (lambda request: telegram_error(401, "Unauthorized"), True, "telegram_token_rejected"),
], ids=["resend delivered", "resend refused too: dropped", "resend 429", "resend 500", "resend 401"])
async def test_a_refused_keyboard_is_resent_once_as_text_alone_and_that_answer_settles_the_push(tg_client, uow_factory, session_factory, telegram, desk, resend, kept, error):
    binding, secret = desk
    await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, {"reply": "Pick one", "actions": BUTTONS})
    # An earlier failure: the desk shows it and is held.
    telegram.respond["sendMessage"] = lambda request: telegram_error(500, "Internal Server Error")
    await _pass(tg_client)
    telegram.requests.clear()
    telegram.respond["sendMessage"] = _keyboard_refused_then(resend)
    await _pass(tg_client, utcnow() + PAST_BACKOFF)
    with_keyboard, text_alone = _sent(telegram)
    assert _buttons(with_keyboard) and text_alone == {key: value for key, value in with_keyboard.items() if key != "reply_markup"}
    assert len(await _rows(session_factory)) == (1 if kept else 0)
    failing_since, last_error, held = await _desk_status(session_factory, binding.id)
    assert (last_error, held) == (error, 1 if kept else 0)
    assert (failing_since is not None) is kept


async def test_a_refused_message_without_a_keyboard_is_not_resent(tg_client, uow_factory, session_factory, telegram, desk):
    binding, secret = desk
    await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, REPLY)
    telegram.respond["sendMessage"] = lambda request: telegram_error(400, "Bad Request: chat not found")
    await _pass(tg_client)
    assert len(_sent(telegram)) == 1
    assert await _rows(session_factory) == []


# ---- a push answered after the desk's setup changed ----------------------------------------------

class _HeldFailure:
    """Telegram holds the push until `release` is set, then answers 500."""

    def __init__(self):
        self.entered, self.release = asyncio.Event(), asyncio.Event()

    async def __call__(self, request):
        self.entered.set()
        await self.release.wait()
        return telegram_error(500, "Internal Server Error")


async def _disconnect(client, django, binding):
    assert (await disconnect(client, django, binding)).status_code == 204


async def _reconnect(client, django, binding):
    assert (await connect(client, django, binding)).status_code == 200


@pytest.mark.parametrize(("change", "rows_after"), [(_disconnect, 0), (_reconnect, 1)], ids=["disconnected", "connected anew"])
async def test_a_push_answered_after_the_desk_changed_its_telegram_connection_marks_nothing(tg_client, uow_factory, session_factory, django, telegram, desk, change, rows_after):
    binding, secret = desk
    await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, REPLY)
    held = _HeldFailure()
    telegram.respond["sendMessage"] = held
    pushing = asyncio.create_task(_pass(tg_client))
    await asyncio.wait_for(held.entered.wait(), 5)
    await change(tg_client, django, binding)
    held.release.set()
    await asyncio.wait_for(pushing, 5)
    # The failure was the old connection's: the desk as it is now shows none and is not held.
    assert await _desk_status(session_factory, binding.id) == (None, "", 0)
    assert len(await _rows(session_factory)) == rows_after


async def _until_one_waits_on_a_lock(session_factory, timeout: float = 5.0) -> None:
    """Wait until a session of this test database waits on a lock; fail after `timeout` seconds."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        async with session_factory() as session:
            waiting = await session.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"))
        if waiting:
            return
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("nothing waits on a lock")
        await asyncio.sleep(0.02)


@pytest.mark.parametrize(("reconnected", "expected_error"), [(True, ""), (False, "expired")], ids=["connected anew meanwhile", "unchanged"])
async def test_a_push_dropped_past_its_age_marks_the_desk_expired_only_while_its_connection_stands(tg_client, uow_factory, session_factory, django, telegram, desk, reconnected, expected_error):
    binding, secret = desk
    await telegram_turn(tg_client, uow_factory, session_factory, binding, secret, 42, REPLY)
    [row] = await _rows(session_factory)
    async with session_factory() as session:
        await session.execute(text("UPDATE delivery SET created_at = now() - interval '25 hours' WHERE seq = :seq"), {"seq": row["seq"]})
        await session.commit()
    # A key-share lock on the row lets the claim lease it but holds the drop's delete: the push
    # is claimed with the connection as it is, and settled after the change below.
    blocker = session_factory()
    try:
        await blocker.execute(text("SELECT 1 FROM delivery WHERE seq = :seq FOR KEY SHARE"), {"seq": row["seq"]})
        pushing = asyncio.create_task(_pass(tg_client))
        await _until_one_waits_on_a_lock(session_factory)
        if reconnected:
            await _reconnect(tg_client, django, binding)
    finally:
        await blocker.rollback()
        await blocker.close()
    await asyncio.wait_for(pushing, 5)
    assert await _rows(session_factory) == []
    assert _sent(telegram) == []
    failing_since, last_error, held = await _desk_status(session_factory, binding.id)
    assert (last_error, held, failing_since is not None) == (expected_error, 0, bool(expected_error))
