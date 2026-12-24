"""Pushes to a desk's bot: the outbox rows events write, and the delivery passes that send them."""

import asyncio
import contextlib
import hashlib
import hmac
import json
import re
import time
from collections import Counter
from datetime import timedelta
from uuid import UUID

import httpx
import pytest
from common.utils import new_id, utcnow
from application.orchestrators.delivery import Deliverer
from domain.enums import DeliveryType
from domain.models import Delivery
from infrastructure.database import repositories
from infrastructure.database.config import make_session_factory
from infrastructure.database.repositories import CLAIM_LOCK_KEY
from infrastructure.database.unit_of_work import SQLAlchemyUnitOfWork
from litestar.testing import AsyncTestClient
from loguru import logger
from main import create_app
from sqlalchemy import text
from tests.bot_api import (
    DELIVERY_HOST,
    DELIVERY_URL,
    PUBLIC_ADDRESS,
    FakeHostResolver,
    Gate,
    Receiver,
    add_bot_desk,
    bot_turn,
    create_bot_key,
    desk_admin,
    finish_run,
    post_message,
)
from tests.factories import make_binding, make_conversation

OPERATOR = "/chat/operator/v1"
ORIGIN = "https://example.com"
REPLY = {"reply": "Hello"}
# A result that answers and hands the conversation to a person: two rows, in this order.
REPLY_AND_HAND_OFF = {"reply": "Let me get someone", "request_human": True}
BODY_KEYS = {"id", "type", "binding_id", "conversation_id", "chat_user_id", "created_at", "data"}
# The push timeout (PUSH_TIMEOUT_SECONDS, 10 s) + 30 s.
LEASE = timedelta(seconds=40)
# Past the longest backoff: every failed row is due again.
PAST_BACKOFF = timedelta(seconds=601)


@pytest.fixture
def receiver():
    return Receiver()


@pytest.fixture
def resolver():
    return FakeHostResolver({DELIVERY_HOST: [PUBLIC_ADDRESS]})


@pytest.fixture
async def bot_client(settings, session_factory, django, redis_client, receiver, resolver):
    """The app pushing to `receiver`, resolving hosts with `resolver`; passes run only when a test asks."""
    app = create_app(settings, django_transport=django.transport, redis_client=redis_client, delivery_transport=receiver.transport, host_resolver=resolver, run_delivery_loop=False)
    async with AsyncTestClient(app=app) as client:
        yield client


@pytest.fixture
async def desk(bot_client, uow_factory, django):
    """A desk with a bot key and a delivery URL: (binding, key)."""
    return await add_bot_desk(bot_client, uow_factory, django, delivery_url=DELIVERY_URL)


async def _pass(client, now=None) -> int:
    """One delivery round; returns how many rows it claimed."""
    return await client.app.state.deliverer.run_once(now or utcnow())


async def _drain(client, session_factory, passes=40) -> None:
    for _ in range(passes):
        if not await _rows(session_factory):
            return
        await _pass(client)
    raise AssertionError("rows still pending")


async def _rows(session_factory) -> list[dict]:
    async with session_factory() as session:
        result = await session.execute(text("SELECT seq, conversation_id, type, attempts, next_attempt_at, leased_until, created_at FROM delivery ORDER BY seq"))
        return [dict(row._mapping) for row in result]


async def _desk_status(uow_factory, binding_id):
    async with uow_factory() as uow:
        stored = await uow.bindings.get(binding_id)
    return stored.delivery_failing_since, stored.delivery_last_error


def _body_type(request) -> str:
    return json.loads(request.content)["type"]


# ---- which events become rows --------------------------------------------------------------------

async def test_every_bot_side_event_of_a_bot_conversation_is_pushed_once_and_nothing_else(bot_client, desk, uow_factory, session_factory, django, receiver):
    binding, key = desk
    admin = desk_admin(django)
    actions = [{"type": "buttons", "buttons": [{"id": "refund", "label": "Refund"}]}]
    conversation_id = await bot_turn(bot_client, uow_factory, binding, key, "tg-42", {**REPLY_AND_HAND_OFF, "actions": actions})
    url = f"{OPERATOR}/conversations/{conversation_id}"
    assert (await bot_client.post(f"{url}/claim", json={}, headers=admin)).status_code == 200
    assert (await bot_client.post(f"{url}/messages", json={"content": "Hi, Mike here"}, headers=admin)).status_code == 201
    assert (await post_message(bot_client, binding, key, "tg-42", "thanks")).json()["state"] == "forwarded_to_operator"
    assert (await bot_client.post(f"{url}/close", json={}, headers=admin)).status_code == 200
    # A widget conversation on the same desk is never pushed.
    created = (await bot_client.post("/chat/public/v1/conversations", json={"public_key": binding.public_key}, headers={"Origin": ORIGIN})).json()
    visitor = {"Authorization": f"Bearer {created['visitor_token']}", "Origin": ORIGIN}
    assert (await bot_client.post(f"/chat/public/v1/conversations/{created['conversation_id']}/messages", json={"content": "hi"}, headers=visitor)).status_code == 202
    await finish_run(bot_client, uow_factory, created["conversation_id"], REPLY)

    await _drain(bot_client, session_factory)
    bodies = receiver.bodies
    assert all(set(body) == BODY_KEYS for body in bodies), bodies
    assert {(body["binding_id"], body["conversation_id"], body["chat_user_id"]) for body in bodies} == {(str(binding.id), conversation_id, "tg-42")}
    assert len({body["id"] for body in bodies}) == len(bodies)
    assert [body["type"] for body in bodies] == ["message.created", "conversation.mode_changed", "conversation.mode_changed", "message.created", "conversation.closed"]
    bot_reply, handed_off, taken_over, operator_reply, closed = (body["data"] for body in bodies)
    assert {key: bot_reply["message"].get(key) for key in ("role", "content", "actions", "visible_name")} == {"role": "assistant", "content": "Let me get someone", "actions": actions, "visible_name": None}
    assert {"id", "role", "content", "actions", "created_at"} <= set(bot_reply["message"]) <= {"id", "role", "content", "actions", "visible_name", "created_at"}
    assert (handed_off, taken_over, closed) == ({"mode": "awaiting_human"}, {"mode": "human"}, {"reason": "resolved"})
    assert {key: operator_reply["message"].get(key) for key in ("role", "content", "visible_name")} == {"role": "operator", "content": "Hi, Mike here", "visible_name": "Support"}


async def test_the_rows_of_one_transaction_keep_its_event_order(bot_client, desk, uow_factory, session_factory):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY_AND_HAND_OFF)
    assert [row["type"] for row in await _rows(session_factory)] == ["message.created", "conversation.mode_changed"]


# ---- sending -------------------------------------------------------------------------------------

async def test_a_push_is_signed_over_its_raw_body_with_the_desks_key(bot_client, desk, uow_factory, session_factory, receiver):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY)
    before = int(time.time())
    await _pass(bot_client)
    [request] = receiver.requests
    raw = request.content
    assert request.headers["Content-Type"].startswith("application/json")
    assert request.headers["X-Chat-Delivery-Id"] == receiver.bodies[0]["id"]
    match = re.fullmatch(r"t=(\d+),v1=([0-9a-f]{64})", request.headers["X-Chat-Signature"])
    assert match, request.headers["X-Chat-Signature"]
    timestamp, signature = match.groups()
    assert hmac.compare_digest(signature, hmac.new(key.encode(), f"{timestamp}.".encode() + raw, hashlib.sha256).hexdigest())
    assert before - 5 <= int(timestamp) <= time.time() + 5
    assert await _rows(session_factory) == []


async def test_a_retried_failure_holds_every_conversation_of_its_desk_and_no_other_desk(bot_client, desk, uow_factory, session_factory, django, receiver):
    binding, key = desk
    other_desk, other_key = await add_bot_desk(bot_client, uow_factory, django, delivery_url=DELIVERY_URL)
    failing = await bot_turn(bot_client, uow_factory, binding, key, "tg-a", REPLY_AND_HAND_OFF)
    receiver.respond = lambda request: httpx.Response(500 if json.loads(request.content)["conversation_id"] == failing else 200)
    now = utcnow()
    await _pass(bot_client, now)
    # A long hold, as after many failed windows: the pass below runs inside it however slow the setup is.
    await _execute(session_factory, "UPDATE delivery_backoff SET retry_at = now() + interval '1 hour' WHERE binding_id = :id", id=binding.id)
    waiting = await bot_turn(bot_client, uow_factory, binding, key, "tg-b", REPLY)
    healthy = await bot_turn(bot_client, uow_factory, other_desk, other_key, "tg-c", REPLY)
    await _pass(bot_client)
    assert [(body["conversation_id"], body["type"]) for body in receiver.bodies] == [(failing, "message.created"), (healthy, "message.created")]
    assert [(str(row["conversation_id"]), row["type"], row["attempts"]) for row in await _rows(session_factory)] == [
        (failing, "message.created", 1),
        (failing, "conversation.mode_changed", 0),
        (waiting, "message.created", 0),
    ]


async def test_a_refusal_drops_the_row_marks_the_desk_and_lets_the_next_row_go(bot_client, desk, uow_factory, session_factory, receiver):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY_AND_HAND_OFF)
    receiver.respond = lambda request: httpx.Response(403 if _body_type(request) == "message.created" else 200, text="go away, internal detail")
    await _pass(bot_client)
    assert [row["type"] for row in await _rows(session_factory)] == ["conversation.mode_changed"]
    failing_since, last_error = await _desk_status(uow_factory, binding.id)
    assert failing_since is not None and last_error == "HTTP 403"
    await _pass(bot_client)
    assert [_body_type(request) for request in receiver.requests] == ["message.created", "conversation.mode_changed"]
    assert await _rows(session_factory) == []


def _respond_with(status: int, **headers):
    return lambda request: httpx.Response(status, headers=headers, text="internal detail")


def _raise(error_type):
    def respond(request):
        raise error_type("no answer", request=request)

    return respond


@pytest.mark.parametrize(("respond", "private", "error"), [
    (_respond_with(408), False, "HTTP 408"),
    (_respond_with(429), False, "HTTP 429"),
    (_respond_with(500), False, "HTTP 500"),
    (_respond_with(302, location="https://elsewhere.example/x"), False, "HTTP 302"),
    (_raise(httpx.ReadTimeout), False, "timeout"),
    (_raise(httpx.ConnectError), False, "connection_error"),
    (_respond_with(200), True, "blocked_address"),
], ids=["408", "429", "500", "a redirect", "timeout", "connection error", "a private address"])
async def test_a_retryable_failure_keeps_the_row_until_a_later_success_clears_the_desk(bot_client, desk, uow_factory, session_factory, receiver, resolver, respond, private, error):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY)
    receiver.respond = respond
    if private:
        # The host moved into the private network after the URL was accepted.
        resolver.answers[DELIVERY_HOST] = ["10.0.0.5"]
    now = utcnow()
    await _pass(bot_client, now)
    [row] = await _rows(session_factory)
    # Backing off, not in flight: the row takes no slot of its desk's share.
    assert row["attempts"] == 1 and row["next_attempt_at"] > now and row["leased_until"] is None
    failing_since, last_error = await _desk_status(uow_factory, binding.id)
    assert failing_since is not None and last_error == error
    # One request at most: a redirect is not followed, a private address is never called.
    assert len(receiver.requests) == (0 if private else 1)
    assert {request.url.path for request in receiver.requests} <= {"/hooks/chat"}
    receiver.respond = _respond_with(200)
    resolver.answers[DELIVERY_HOST] = [PUBLIC_ADDRESS]
    await _pass(bot_client, now + PAST_BACKOFF)
    assert await _rows(session_factory) == []
    assert await _desk_status(uow_factory, binding.id) == (None, "")


async def test_a_row_past_the_max_age_is_dropped_unsent_and_the_desk_shows_expired(bot_client, desk, uow_factory, session_factory, receiver):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY_AND_HAND_OFF)
    receiver.respond = _respond_with(500)
    await _pass(bot_client)
    failing_since, _ = await _desk_status(uow_factory, binding.id)
    stale_id = receiver.bodies[0]["id"]
    oldest = (await _rows(session_factory))[0]["seq"]
    await _execute(session_factory, "UPDATE delivery SET created_at = now() - interval '25 hours' WHERE seq = :seq", seq=oldest)
    await _pass(bot_client, utcnow() + PAST_BACKOFF)
    assert [body["id"] for body in receiver.bodies] == [stale_id]
    assert oldest not in [row["seq"] for row in await _rows(session_factory)]
    # The owner sees a push was lost, though no push failed in this pass; failing since the first failure.
    assert await _desk_status(uow_factory, binding.id) == (failing_since, "expired")


async def test_concurrent_passes_send_each_row_once_and_in_order(bot_client, desk, uow_factory, session_factory, receiver):
    binding, key = desk
    conversations = [await bot_turn(bot_client, uow_factory, binding, key, f"tg-{index}", REPLY_AND_HAND_OFF) for index in range(10)]
    assert len(await _rows(session_factory)) == 20

    async def slow(request):
        await asyncio.sleep(0.02)
        return httpx.Response(200)

    receiver.respond = slow
    deliverer = bot_client.app.state.deliverer
    for _ in range(30):
        if not await _rows(session_factory):
            break
        await asyncio.wait_for(asyncio.gather(deliverer.run_once(utcnow()), deliverer.run_once(utcnow())), timeout=30)
    assert await _rows(session_factory) == []
    bodies = receiver.bodies
    assert len(bodies) == 20 and set(Counter(body["id"] for body in bodies).values()) == {1}
    for conversation_id in conversations:
        first, second = (body["id"] for body in bodies if body["conversation_id"] == conversation_id)
        assert receiver.events.index(("end", first)) < receiver.events.index(("start", second)), conversation_id


async def test_a_push_holds_no_lock_and_a_dead_pass_holds_its_desks_share_only_until_the_lease_ends(bot_client, desk, uow_factory, session_factory, django, receiver):
    binding, key = desk
    admin = desk_admin(django)
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY)
    gate = Gate()
    receiver.respond = gate
    pushing = asyncio.create_task(_pass(bot_client))
    await asyncio.wait_for(gate.entered.wait(), 5)
    # While the bot keeps the push waiting, the desk and its widget work as usual.
    renamed = await asyncio.wait_for(bot_client.patch(f"{OPERATOR}/bindings/{binding.id}", json={"name": "Renamed"}, headers=admin), 5)
    assert renamed.status_code == 200, renamed.text
    created = await asyncio.wait_for(bot_client.post("/chat/public/v1/conversations", json={"public_key": binding.public_key}, headers={"Origin": ORIGIN}), 5)
    assert created.status_code == 201, created.text
    gate.release.set()
    await asyncio.wait_for(pushing, 5)
    assert await _rows(session_factory) == []

    # A pass dies with the desk's whole share in flight, and two more rows due.
    await _users(bot_client, uow_factory, binding, key, DESK_SHARE + 2, "tg-dead")
    receiver.respond = Gate()
    now = utcnow()
    dying = asyncio.create_task(_pass(bot_client, now))
    await _until(lambda: len(receiver.requests) == 1 + DESK_SHARE)
    dying.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await dying
    dead = {body["id"] for body in receiver.bodies[1:]}
    leased = [row for row in await _rows(session_factory) if row["attempts"] == 1]
    # In flight until the lease ends, and not due before then.
    assert len(leased) == DESK_SHARE and {(row["leased_until"], row["next_attempt_at"]) for row in leased} == {(now + LEASE, now + LEASE)}
    receiver.respond = _respond_with(200)
    deliverer = bot_client.app.state.deliverer
    # The dead pass's pushes still count while their lease holds: the desk's share is used up.
    assert await deliverer.run_once(now + timedelta(seconds=5)) == 0
    # After the lease they count no more: the desk has its full share again.
    assert await deliverer.run_once(now + LEASE + timedelta(seconds=1)) == DESK_SHARE
    await deliverer.run_once(now + LEASE + timedelta(seconds=1))
    assert await _rows(session_factory) == []
    sent = Counter(body["id"] for body in receiver.bodies[1:])
    # All seven went out; the dead pass's five a second time, as at-least-once allows.
    assert len(sent) == DESK_SHARE + 2 and {delivery_id: times for delivery_id, times in sent.items() if times != 1} == dict.fromkeys(dead, 2)


async def test_a_success_with_the_desk_already_clear_writes_nothing_to_the_desk(bot_client, desk, uow_factory, session_factory):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY_AND_HAND_OFF)

    async def row_version():
        async with session_factory() as session:
            return await session.scalar(text("SELECT xmin::text FROM binding WHERE id = :id"), {"id": binding.id})

    before = await row_version()
    await _drain(bot_client, session_factory)
    assert await row_version() == before


async def test_a_repeated_failure_with_the_desk_already_showing_it_writes_nothing_to_the_desk(bot_client, desk, uow_factory, session_factory, receiver):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY)
    receiver.respond = _respond_with(500)
    now = utcnow()
    await _pass(bot_client, now)
    status = await _desk_status(uow_factory, binding.id)
    assert status[1] == "HTTP 500"

    async def row_version():
        async with session_factory() as session:
            return await session.scalar(text("SELECT xmin::text FROM binding WHERE id = :id"), {"id": binding.id})

    before = await row_version()
    await _pass(bot_client, now + PAST_BACKOFF)
    assert len(receiver.requests) == 2  # the second push did fail too
    assert await row_version() == before
    assert await _desk_status(uow_factory, binding.id) == status


@pytest.mark.parametrize("lost", ["delivery_url = ''", "bot_key_encrypted = NULL"], ids=["its URL", "its key"])
async def test_a_row_whose_desk_lost_its_url_or_key_after_it_was_written_is_deleted_unsent(bot_client, desk, uow_factory, session_factory, receiver, lost):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY)
    assert len(await _rows(session_factory)) == 1
    # Behind the operator API's back, as a change racing the row's write would leave it.
    async with session_factory() as session:
        await session.execute(text(f"UPDATE binding SET {lost} WHERE id = :id"), {"id": binding.id})
        await session.commit()
    await _pass(bot_client)
    assert receiver.requests == []
    assert await _rows(session_factory) == []


async def test_clearing_the_url_or_removing_the_key_deletes_pending_rows_and_deletes_cascade(bot_client, desk, uow_factory, session_factory, django):
    binding, key = desk
    admin = desk_admin(django)
    url = f"{OPERATOR}/bindings/{binding.id}"
    await bot_turn(bot_client, uow_factory, binding, key, "tg-1", REPLY)
    assert len(await _rows(session_factory)) == 1
    assert (await bot_client.patch(url, json={"delivery_url": ""}, headers=admin)).status_code == 200
    assert await _rows(session_factory) == []
    await bot_turn(bot_client, uow_factory, binding, key, "tg-1", REPLY, content="again")
    assert await _rows(session_factory) == []  # no URL, no rows

    assert (await bot_client.patch(url, json={"delivery_url": DELIVERY_URL}, headers=admin)).status_code == 200
    await bot_turn(bot_client, uow_factory, binding, key, "tg-2", REPLY)
    assert len(await _rows(session_factory)) == 1
    assert (await bot_client.delete(f"{url}/bot-key", headers=admin)).status_code == 204
    assert await _rows(session_factory) == []

    key = await create_bot_key(bot_client, django, binding)
    purged = await bot_turn(bot_client, uow_factory, binding, key, "tg-3", REPLY)
    async with session_factory() as session:
        await session.execute(text("DELETE FROM conversation WHERE id = :id"), {"id": UUID(purged)})
        await session.commit()
    assert await _rows(session_factory) == []
    await bot_turn(bot_client, uow_factory, binding, key, "tg-4", REPLY)
    assert len(await _rows(session_factory)) == 1
    assert (await bot_client.delete(url, headers=admin)).status_code == 204
    assert await _rows(session_factory) == []


async def test_a_success_clears_a_failure_written_after_its_pass_read_the_desk(bot_client, desk, uow_factory, session_factory, receiver):
    # The desk shows the latest outcome: a pass's own snapshot of the desk may be out of date.
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-ok", REPLY)
    gate = Gate()
    receiver.respond = lambda request: httpx.Response(500) if json.loads(request.content)["chat_user_id"] == "tg-failing" else gate(request)
    # This pass reads the desk while its status is clear, then waits on the bot.
    slow_pass = asyncio.create_task(_pass(bot_client))
    await asyncio.wait_for(gate.entered.wait(), 5)
    await bot_turn(bot_client, uow_factory, binding, key, "tg-failing", REPLY)
    await _pass(bot_client)
    assert (await _desk_status(uow_factory, binding.id))[1] == "HTTP 500"
    gate.release.set()
    await asyncio.wait_for(slow_pass, 5)
    assert await _desk_status(uow_factory, binding.id) == (None, "")


async def test_a_failed_push_waits_its_backoff_from_when_the_bot_answered(bot_client, desk, uow_factory, session_factory, receiver):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY)
    answered = []

    async def slow_failure(request):
        await asyncio.sleep(0.5)
        answered.append(utcnow())
        return httpx.Response(500)

    receiver.respond = slow_failure
    await _pass(bot_client, utcnow())
    [row] = await _rows(session_factory)
    # The first failure waits 1 s; counted from the pass's start, a slow bot would get less.
    assert row["next_attempt_at"] >= answered[0] + timedelta(seconds=1)


SECOND_ADDRESS = "93.184.215.14"
# Global, so only "nobody checked it" keeps a push away from it.
UNCHECKED_ADDRESS = "93.184.216.99"


def _refuse(request):
    raise httpx.ConnectError("connection refused", request=request)


def _one_lookup_then(resolver, checked: list[str], later: list[str]) -> None:
    """The host resolves to `checked` once, and to `later` on any lookup after (DNS rebinding)."""
    lookups = []

    async def resolve(host):
        lookups.append(host)
        return list(checked if len(lookups) == 1 else later)

    resolver.resolve = resolve


async def test_a_refused_connection_moves_the_push_to_the_next_checked_address_and_never_further(bot_client, desk, uow_factory, session_factory, receiver, resolver):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY_AND_HAND_OFF)
    contacted = []

    def answer(refused: set[str]):
        def respond(request):
            # Read now: the sender points the same request at each address in turn.
            contacted.append((request.url.host, request.headers["Host"]))
            return _refuse(request) if request.url.host in refused else httpx.Response(200)

        return respond

    _one_lookup_then(resolver, [PUBLIC_ADDRESS, SECOND_ADDRESS], [UNCHECKED_ADDRESS])
    receiver.respond = answer({PUBLIC_ADDRESS})
    await _pass(bot_client)
    assert contacted == [(PUBLIC_ADDRESS, DELIVERY_HOST), (SECOND_ADDRESS, DELIVERY_HOST)]
    assert [row["type"] for row in await _rows(session_factory)] == ["conversation.mode_changed"]  # the first went out
    assert await _desk_status(uow_factory, binding.id) == (None, "")

    # Every checked address refuses: the push fails, with no other address tried.
    contacted.clear()
    _one_lookup_then(resolver, [PUBLIC_ADDRESS, SECOND_ADDRESS], [UNCHECKED_ADDRESS])
    receiver.respond = answer({PUBLIC_ADDRESS, SECOND_ADDRESS, UNCHECKED_ADDRESS, DELIVERY_HOST})
    await _pass(bot_client)
    assert contacted == [(PUBLIC_ADDRESS, DELIVERY_HOST), (SECOND_ADDRESS, DELIVERY_HOST)]
    assert (await _desk_status(uow_factory, binding.id))[1] == "connection_error"
    assert [row["type"] for row in await _rows(session_factory)] == ["conversation.mode_changed"]


# ---- the first pending row of a conversation -----------------------------------------------------

async def _execute(session_factory, sql: str, **params) -> None:
    async with session_factory() as session:
        await session.execute(text(sql), params)
        await session.commit()


def _first_answered(status: int):
    async def arrange(receiver, session_factory, binding_id, first_seq):
        receiver.respond = lambda request: httpx.Response(status if _body_type(request) == "message.created" else 200)

    return arrange


async def _first_past_the_max_age(receiver, session_factory, binding_id, first_seq):
    await _execute(session_factory, "UPDATE delivery SET created_at = now() - interval '25 hours' WHERE seq = :seq", seq=first_seq)


def _desk_lost(change: str):
    # Behind the operator API's back, as a change racing the rows' write would leave it.
    async def arrange(receiver, session_factory, binding_id, first_seq):
        await _execute(session_factory, f"UPDATE binding SET {change} WHERE id = :id", id=binding_id)

    return arrange


FIRST_ROW_GONE = {
    "delivered": (_first_answered(200), True),
    "refused with a 4xx": (_first_answered(403), True),
    "past the max age": (_first_past_the_max_age, True),
    "the desk lost its URL": (_desk_lost("delivery_url = ''"), False),
    "the desk lost its key": (_desk_lost("bot_key_encrypted = NULL"), False),
}


@pytest.mark.parametrize(("arrange", "next_is_sent"), FIRST_ROW_GONE.values(), ids=FIRST_ROW_GONE.keys())
async def test_the_row_behind_the_first_becomes_due_once_the_first_is_gone(bot_client, desk, uow_factory, session_factory, receiver, arrange, next_is_sent):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY_AND_HAND_OFF)
    first, second = await _rows(session_factory)
    # Only the first row has a time; the one behind it gets one when the first is gone.
    assert (first["next_attempt_at"], second["next_attempt_at"]) == (first["created_at"], None)
    await arrange(receiver, session_factory, binding.id, first["seq"])
    await _pass(bot_client)
    [promoted] = await _rows(session_factory)
    assert (promoted["seq"], promoted["attempts"], promoted["next_attempt_at"]) == (second["seq"], 0, second["created_at"])
    await _pass(bot_client)
    assert await _rows(session_factory) == []
    assert ("conversation.mode_changed" in [_body_type(request) for request in receiver.requests]) is next_is_sent


async def test_rows_behind_a_backing_off_first_row_stay_out_of_every_pass(bot_client, desk, uow_factory, session_factory, django, receiver):
    binding, key = desk
    # Another desk: only the rows' own order is under test, not how one desk's failures hold its other pushes.
    other_desk, other_key = await add_bot_desk(bot_client, uow_factory, django, delivery_url=DELIVERY_URL)
    for content in ("one", "two", "three"):
        failing = await bot_turn(bot_client, uow_factory, binding, key, "tg-failing", REPLY, content=content)
    receiver.respond = _respond_with(500)
    now = utcnow()
    await _pass(bot_client, now)
    first, *behind = await _rows(session_factory)
    # The reschedule moves only the first row; the rows behind it still have no time.
    assert (first["attempts"], first["next_attempt_at"] > now) == (1, True)
    assert [(row["attempts"], row["next_attempt_at"]) for row in behind] == [(0, None), (0, None)]
    # A long backoff, as after many failures.
    await _execute(session_factory, "UPDATE delivery SET next_attempt_at = now() + interval '1 hour' WHERE seq = :seq", seq=first["seq"])
    healthy = await bot_turn(bot_client, uow_factory, other_desk, other_key, "tg-healthy", REPLY)
    receiver.respond = _respond_with(200)
    receiver.requests.clear()
    assert await bot_client.app.state.deliverer.run_once(utcnow()) == 1  # the rows it claimed
    assert [body["conversation_id"] for body in receiver.bodies] == [healthy]
    assert [(str(row["conversation_id"]), row["attempts"]) for row in await _rows(session_factory)] == [(failing, 1), (failing, 0), (failing, 0)]


async def _write_behind(uow_factory, conversation_id, delivery: Delivery) -> None:
    async with uow_factory() as writer:
        # As every event's writer does: under the conversation's row lock.
        await writer.conversations.get(conversation_id, for_update=True)
        await writer.deliveries.add(delivery)
        await writer.commit()


async def _delete_first(uow_factory, seq: int) -> None:
    async with uow_factory() as deliverer:
        await deliverer.deliveries.delete(seq)
        await deliverer.commit()


@pytest.mark.parametrize("first", ["the writer", "the deliverer"])
async def test_a_row_written_while_the_first_row_is_deleted_becomes_due_in_either_order(bot_client, desk, uow_factory, session_factory, receiver, first):
    binding, key = desk
    conversation_id = UUID(await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY))
    [head] = await _rows(session_factory)
    behind_id = new_id()
    behind = Delivery(
        id=behind_id, binding_id=binding.id, conversation_id=conversation_id, type=DeliveryType.MESSAGE_CREATED,
        payload={"id": str(behind_id), "type": "message.created"}, attempts=0, next_attempt_at=None, created_at=utcnow(),
    )
    if first == "the writer":
        async with uow_factory() as writer:
            await writer.conversations.get(conversation_id, for_update=True)
            await writer.deliveries.add(behind)
            deleting = asyncio.create_task(_delete_first(uow_factory, head["seq"]))
            await asyncio.sleep(0.5)  # long enough for the delete to finish, were it not made to wait
            await writer.commit()
        await asyncio.wait_for(deleting, 5)
    else:
        async with uow_factory() as deliverer:
            await deliverer.deliveries.delete(head["seq"])
            writing = asyncio.create_task(_write_behind(uow_factory, conversation_id, behind))
            await asyncio.sleep(0.5)  # long enough for the write to finish, were it not made to wait
            await deliverer.commit()
        await asyncio.wait_for(writing, 5)
    [row] = await _rows(session_factory)
    assert row["next_attempt_at"] == row["created_at"]
    await _pass(bot_client)
    assert [body["id"] for body in receiver.bodies] == [str(behind_id)]
    assert await _rows(session_factory) == []


# ---- sharing the pushes fairly between desks -----------------------------------------------------

# The pushes in flight at once, on all workers together: per desk (a held desk's probe is one
# push), and per org over all its desks.
DESK_SHARE = 5
ORG_SHARE = 10
# One worker's pushes in flight at once.
POOL_SIZE = 50


async def _until(condition, timeout: float = 5.0) -> None:
    """Wait until `condition()` (sync or async) is true; fail after `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        result = condition()
        if asyncio.iscoroutine(result):
            result = await result
        if result:
            return
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting")
        await asyncio.sleep(0.05)


def _sent_to(receiver, binding) -> int:
    return sum(1 for body in receiver.bodies if body["binding_id"] == str(binding.id))


async def _hold(session_factory, binding_id):
    """The desk's hold: (failures, retry_at), or None when its pushes may go."""
    async with session_factory() as session:
        row = (await session.execute(text("SELECT failures, retry_at FROM delivery_backoff WHERE binding_id = :id"), {"id": binding_id})).one_or_none()
    return tuple(row) if row else None


async def _users(client, uow_factory, binding, key, count: int, prefix: str) -> None:
    """`count` conversations on the desk, one pending push each."""
    for index in range(count):
        await bot_turn(client, uow_factory, binding, key, f"{prefix}-{index}", REPLY)


async def test_a_desk_takes_at_most_five_pushes_in_flight_counted_over_every_worker(bot_client, desk, uow_factory, session_factory, django, receiver):
    busy, busy_key = desk
    quiet, quiet_key = await add_bot_desk(bot_client, uow_factory, django, delivery_url=DELIVERY_URL)
    await _users(bot_client, uow_factory, busy, busy_key, 12, "tg-busy")
    await _users(bot_client, uow_factory, quiet, quiet_key, 1, "tg-quiet")
    release = asyncio.Event()

    async def hold_the_busy_desk(request):
        if json.loads(request.content)["binding_id"] == str(busy.id):
            await release.wait()
        return httpx.Response(200)

    receiver.respond = hold_the_busy_desk
    deliverer = bot_client.app.state.deliverer
    # The busy desk's twelve are older than the quiet desk's one; a claim still takes the quiet one.
    first_round = asyncio.create_task(deliverer.run_once(utcnow()))
    await _until(lambda: len(receiver.requests) == DESK_SHARE + 1)
    assert (_sent_to(receiver, busy), _sent_to(receiver, quiet)) == (DESK_SHARE, 1)
    # Another worker, its pool all free, while the busy desk's five are in flight on the first: it
    # takes none of the desk's seven others, and the quiet desk's new row.
    other_worker = Deliverer(
        uow_factory,
        sender=bot_client.app.state.delivery_sender,
        cipher=bot_client.app.state.cipher,
        telegram=bot_client.app.state.telegram,
    )
    await _users(bot_client, uow_factory, quiet, quiet_key, 1, "tg-quiet-again")
    assert await other_worker.run_once(utcnow()) == 1
    assert (_sent_to(receiver, busy), _sent_to(receiver, quiet)) == (DESK_SHARE, 2)
    release.set()
    assert await asyncio.wait_for(first_round, 5) == DESK_SHARE + 1
    # Their pushes done, the desk has its full share again.
    assert await deliverer.run_once(utcnow()) == DESK_SHARE
    assert len(await _rows(session_factory)) == 2


async def _add_desks(uow_factory, *desks) -> None:
    async with uow_factory() as uow:
        for desk in desks:
            await uow.bindings.add(desk)
        await uow.commit()


async def _queue(uow_factory, binding, count: int, *, age: timedelta = timedelta(0)) -> list[int]:
    """`count` conversations on the desk, one due push each, written `age` ago; returns the rows' seqs.

    Written straight to the outbox: these tests are about who gets a slot, not which events make rows.
    """
    seqs = []
    async with uow_factory() as uow:
        for _ in range(count):
            conversation = make_conversation(binding)
            await uow.conversations.add(conversation)
            delivery_id = new_id()
            payload = {"id": str(delivery_id), "type": "message.created", "binding_id": str(binding.id), "conversation_id": str(conversation.id)}
            seqs.append(await uow.deliveries.add(Delivery(
                id=delivery_id, binding_id=binding.id, conversation_id=conversation.id, type=DeliveryType.MESSAGE_CREATED,
                payload=payload, attempts=0, next_attempt_at=None, created_at=utcnow() - age,
            )))
        await uow.commit()
    return seqs


async def _claim(uow_factory, limit: int = POOL_SIZE) -> list[Delivery]:
    """One claim, committed, as a worker with `limit` free slots makes it: reading the clock when its turn comes."""
    async with uow_factory() as uow:
        claimed = await uow.deliveries.claim_due(utcnow, LEASE, limit, per_desk=DESK_SHARE, per_org=ORG_SHARE)
        await uow.commit()
    return claimed


async def test_slow_desks_filling_a_workers_pool_never_keep_another_orgs_push_past_the_next_free_slot(bot_client, uow_factory, session_factory, django, receiver):
    # Ten desks, each in an org of its own, whose bots answer 200 only when the test lets them, with
    # backlogs deeper than their shares and older than anything else: together they fill the pool.
    attackers = [(await add_bot_desk(bot_client, uow_factory, django, delivery_url=DELIVERY_URL, org_id=100 + index))[0] for index in range(POOL_SIZE // DESK_SHARE)]
    for attacker in attackers:
        await _queue(uow_factory, attacker, DESK_SHARE + 3, age=timedelta(hours=1))
    victim, _ = await add_bot_desk(bot_client, uow_factory, django, delivery_url=DELIVERY_URL, org_id=200)
    answers: dict[str, asyncio.Event] = {}
    answering_all = asyncio.Event()
    in_flight, most_in_flight = Counter(), Counter()

    async def slow_attackers(request):
        body = json.loads(request.content)
        desk_id = body["binding_id"]
        in_flight[desk_id] += 1
        most_in_flight[desk_id] = max(most_in_flight[desk_id], in_flight[desk_id])
        try:
            if desk_id != str(victim.id) and not answering_all.is_set():
                await answers.setdefault(body["id"], asyncio.Event()).wait()
            return httpx.Response(200)
        finally:
            in_flight[desk_id] -= 1

    receiver.respond = slow_attackers
    loop = asyncio.create_task(bot_client.app.state.deliverer.run_forever(0.05))
    try:
        await _until(lambda: len(receiver.requests) == POOL_SIZE)
        assert Counter(body["binding_id"] for body in receiver.bodies) == {str(attacker.id): DESK_SHARE for attacker in attackers}
        await _queue(uow_factory, victim, 1)
        # One attacker push ends: its desk could take one more, and its rows are the oldest.
        answers[receiver.bodies[0]["id"]].set()
        await _until(lambda: len(receiver.requests) > POOL_SIZE)
        assert receiver.bodies[POOL_SIZE]["binding_id"] == str(victim.id)
        answering_all.set()
        for answer in answers.values():
            answer.set()

        async def all_sent():
            return not await _rows(session_factory)

        await _until(all_sent, timeout=20)
    finally:
        loop.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await loop
    # Through every refill of the pool, no attacker desk had more than its share in flight.
    assert {most_in_flight[str(attacker.id)] for attacker in attackers} == {DESK_SHARE}


async def test_a_desk_with_nothing_in_flight_gets_the_next_slot_before_an_older_backlog(uow_factory):
    busy, quiet = make_binding(org_id=1), make_binding(org_id=2)
    await _add_desks(uow_factory, busy, quiet)
    backlog = await _queue(uow_factory, busy, 4, age=timedelta(hours=1))
    assert [row.seq for row in await _claim(uow_factory, limit=1)] == backlog[:1]
    fresh = await _queue(uow_factory, quiet, 1)
    # One free slot: the busy desk has one push in flight and older rows, the quiet one neither.
    assert [row.seq for row in await _claim(uow_factory, limit=1)] == fresh


async def test_an_orgs_desks_take_turns_within_its_share_and_other_orgs_keep_theirs(uow_factory):
    desks = [make_binding(org_id=1) for _ in range(3)]
    other = make_binding(org_id=2)
    await _add_desks(uow_factory, *desks, other)
    for index, desk in enumerate(desks):
        # The first desk's backlog is the oldest: by age alone it would take its whole share first.
        await _queue(uow_factory, desk, DESK_SHARE, age=timedelta(hours=3 - index))
    claimed = await _claim(uow_factory)
    assert sorted(Counter(row.binding_id for row in claimed).values()) == [3, 3, 4]
    # The org's share is used up: its five others wait, while another org's desk gets its rows.
    others = await _queue(uow_factory, other, 2)
    assert [row.seq for row in await _claim(uow_factory)] == others
    # One of the org's pushes ends: the org has one slot again.
    async with uow_factory() as uow:
        await uow.deliveries.delete(claimed[0].seq)
        await uow.commit()
    [next_row] = await _claim(uow_factory)
    assert next_row.binding_id in {desk.id for desk in desks}


async def test_a_claim_counts_the_pushes_of_a_claim_still_committing_on_another_worker(uow_factory):
    desks = [make_binding(org_id=1) for _ in range(3)]
    await _add_desks(uow_factory, *desks)
    for desk in desks[:2]:
        await _queue(uow_factory, desk, DESK_SHARE, age=timedelta(hours=1))
    async with uow_factory() as first_worker:
        assert len(await first_worker.deliveries.claim_due(utcnow, LEASE, POOL_SIZE, per_desk=DESK_SHARE, per_org=ORG_SHARE)) == ORG_SHARE
        # A third desk of the org gets a push, and another worker claims, before the first claim commits.
        await _queue(uow_factory, desks[2], 1)
        second_claim = asyncio.create_task(_claim(uow_factory))
        await asyncio.sleep(0.5)  # long enough for the second claim to finish, were it not made to wait
        await first_worker.commit()
    # It counted the first claim's ten: the org's share is used up, and the new desk's row waits.
    assert await asyncio.wait_for(second_claim, 5) == []


# ---- the claim's time limit ----------------------------------------------------------------------

# Words of the SQL a cancelled claim ran: none may reach the log.
CLAIM_SQL = ("SELECT", "UPDATE", "pg_advisory", "statement_timeout", "canceling statement", "delivery.")


def _engine(session_factory):
    return session_factory.kw["bind"]


async def _hold_the_claim_lock(connection) -> None:
    """Another worker's claim, still holding its turn."""
    await connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": CLAIM_LOCK_KEY})


async def _stall_the_claim_statement(connection) -> None:
    """The claim gets its turn, and its UPDATE then cannot finish (as under a slow database)."""
    await connection.execute(text("LOCK TABLE delivery IN SHARE MODE"))


@pytest.mark.parametrize("stall", [_hold_the_claim_lock, _stall_the_claim_statement], ids=["waiting for its turn", "claiming"])
async def test_a_claim_past_its_time_limit_leases_nothing_and_the_next_claim_takes_the_rows(bot_client, desk, uow_factory, session_factory, receiver, monkeypatch, stall):
    binding, key = desk
    await _users(bot_client, uow_factory, binding, key, 2, "tg")
    monkeypatch.setattr(repositories, "CLAIM_STATEMENT_TIMEOUT", "100ms")
    records = []
    sink_id = logger.add(lambda message: records.append(message.record), level="WARNING")
    try:
        async with _engine(session_factory).connect() as other_worker:
            await other_worker.begin()
            await stall(other_worker)
            # Bounded here as well: a claim without its limit would wait for as long as the stall lasts.
            claimed = await asyncio.wait_for(_pass(bot_client), 5)
            await other_worker.rollback()
    finally:
        logger.remove(sink_id)
    assert claimed == 0 and receiver.requests == []
    # Its transaction rolled back: no row leased, no attempt counted.
    assert [(row["attempts"], row["leased_until"]) for row in await _rows(session_factory)] == [(0, None), (0, None)]
    # One warning, not an error, and none of the cancelled statement's text.
    [record] = records
    assert record["level"].name == "WARNING" and record["exception"] is None
    assert not [word for word in CLAIM_SQL if word in record["message"]]
    monkeypatch.undo()
    assert await _pass(bot_client) == 2
    assert len(receiver.requests) == 2


async def test_a_claim_that_waited_for_its_turn_leases_from_when_its_turn_came(uow_factory, session_factory):
    binding = make_binding(org_id=1)
    await _add_desks(uow_factory, binding)
    await _queue(uow_factory, binding, 1)
    async with _engine(session_factory).connect() as other_worker:
        await other_worker.begin()
        await _hold_the_claim_lock(other_worker)
        claim = asyncio.create_task(_claim(uow_factory))
        await asyncio.sleep(1.5)
        assert not claim.done()
        turn_came = utcnow()
        await other_worker.rollback()
    assert len(await asyncio.wait_for(claim, 5)) == 1
    [row] = await _rows(session_factory)
    # The full lease from when it could push, not from when it began to wait (1.5 s earlier).
    assert row["leased_until"] >= turn_came + LEASE


async def test_a_claims_time_limit_ends_with_its_transaction(uow_factory, session_factory):
    binding = make_binding(org_id=1)
    await _add_desks(uow_factory, binding)
    await _queue(uow_factory, binding, 1)
    async with _engine(session_factory).connect() as connection:
        before = (await connection.execute(text("SHOW statement_timeout"))).scalar_one()
        await connection.commit()
        # The claim's transaction on this very connection, as a pooled connection serves one worker after another.
        async with SQLAlchemyUnitOfWork(make_session_factory(connection)) as uow:
            assert len(await uow.deliveries.claim_due(utcnow, LEASE, POOL_SIZE, per_desk=DESK_SHARE, per_org=ORG_SHARE)) == 1
            await uow.commit()
        after = (await connection.execute(text("SHOW statement_timeout"))).scalar_one()
    assert before != repositories.CLAIM_STATEMENT_TIMEOUT
    assert after == before


async def test_after_the_hold_one_probe_goes_and_its_success_gives_the_desk_its_full_share_again(bot_client, desk, uow_factory, session_factory, receiver):
    binding, key = desk
    await _users(bot_client, uow_factory, binding, key, 7, "tg")
    receiver.respond = _respond_with(500)
    await _pass(bot_client)
    assert len(receiver.requests) == DESK_SHARE
    # Inside the hold (1 s after the first failure): not even the two rows never tried go.
    await _pass(bot_client)
    assert len(receiver.requests) == DESK_SHARE
    receiver.respond = _respond_with(200)
    later = utcnow() + PAST_BACKOFF
    await _pass(bot_client, later)
    assert len(receiver.requests) == DESK_SHARE + 1  # one probe, not the desk's share
    await _pass(bot_client, later)
    assert len(receiver.requests) == 2 * DESK_SHARE + 1
    assert await _hold(session_factory, binding.id) is None


async def test_failures_in_one_window_count_once_and_a_failed_probe_doubles_the_hold(bot_client, desk, uow_factory, session_factory, receiver):
    binding, key = desk
    await _users(bot_client, uow_factory, binding, key, 2, "tg")
    receiver.respond = _respond_with(500)
    before = utcnow()
    await _pass(bot_client, before)
    after = utcnow()
    assert len(receiver.requests) == 2
    failures, retry_at = await _hold(session_factory, binding.id)
    assert failures == 1 and before + timedelta(seconds=1) <= retry_at <= after + timedelta(seconds=1)
    await asyncio.sleep(1.2)  # the hold runs out
    before = utcnow()
    await _pass(bot_client, before)
    after = utcnow()
    assert len(receiver.requests) == 3  # the probe, and it failed
    failures, retry_at = await _hold(session_factory, binding.id)
    assert failures == 2 and before + timedelta(seconds=2) <= retry_at <= after + timedelta(seconds=2)


async def _answer_the_probe_with_403(receiver, session_factory):
    receiver.respond = _respond_with(403)


async def _let_the_probe_expire(receiver, session_factory):
    await _execute(session_factory, "UPDATE delivery SET created_at = now() - interval '25 hours'")


@pytest.mark.parametrize(("arrange", "pushes_after"), [
    (_answer_the_probe_with_403, 3),  # the hold is gone: the desk's full share
    (_let_the_probe_expire, 1),  # still held: one probe
], ids=["refused for good", "dropped past the max age"])
async def test_a_final_refusal_lifts_the_hold_and_an_expired_drop_does_not(bot_client, desk, uow_factory, session_factory, receiver, arrange, pushes_after):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-first", REPLY)
    receiver.respond = _respond_with(500)
    await _pass(bot_client)
    await arrange(receiver, session_factory)
    await _pass(bot_client, utcnow() + PAST_BACKOFF)
    assert await _rows(session_factory) == []
    await _users(bot_client, uow_factory, binding, key, 3, "tg-next")
    receiver.respond = _respond_with(200)
    receiver.requests.clear()
    await _pass(bot_client, utcnow() + PAST_BACKOFF)
    assert len(receiver.requests) == pushes_after


async def _clear_the_url(client, url, django, binding):
    assert (await client.patch(url, json={"delivery_url": ""}, headers=desk_admin(django))).status_code == 200


async def _remove_the_key(client, url, django, binding):
    assert (await client.delete(f"{url}/bot-key", headers=desk_admin(django))).status_code == 204


async def _move_the_url(client, url, django, binding):
    moved = await client.patch(url, json={"delivery_url": f"https://{DELIVERY_HOST}/hooks/moved"}, headers=desk_admin(django))
    assert moved.status_code == 200, moved.text


async def _recreate_the_key(client, url, django, binding):
    await create_bot_key(client, django, binding)


async def _delete_the_desk(client, url, django, binding):
    assert (await client.delete(url, headers=desk_admin(django))).status_code == 204


@pytest.mark.parametrize("change", [_clear_the_url, _remove_the_key, _delete_the_desk], ids=["clearing the URL", "removing the key", "deleting the desk"])
async def test_a_desk_that_stops_pushing_loses_its_hold(bot_client, desk, uow_factory, session_factory, django, receiver, change):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY)
    receiver.respond = _respond_with(500)
    await _pass(bot_client)
    assert (await _hold(session_factory, binding.id))[0] == 1
    await change(bot_client, f"{OPERATOR}/bindings/{binding.id}", django, binding)
    # The hold was earned by a URL or key that is gone: pushes set up again start without it.
    assert await _hold(session_factory, binding.id) is None


async def _save_the_same_url(client, url, django, binding):
    assert (await client.patch(url, json={"delivery_url": DELIVERY_URL}, headers=desk_admin(django))).status_code == 200


@pytest.mark.parametrize(("change", "cleared"), [
    (_clear_the_url, True),
    (_remove_the_key, True),
    (_save_the_same_url, False),
], ids=["clearing the URL", "removing the key", "saving the URL unchanged"])
async def test_a_desk_that_stops_pushing_shows_no_stale_failure(bot_client, desk, uow_factory, session_factory, django, receiver, change, cleared):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY)
    receiver.respond = _respond_with(500)
    await _pass(bot_client)
    failing = await _desk_status(uow_factory, binding.id)
    assert failing[0] is not None and failing[1] == "HTTP 500"
    await change(bot_client, f"{OPERATOR}/bindings/{binding.id}", django, binding)
    if cleared:
        # The failure was the old setup's: the owner would read it as the new one's.
        assert await _desk_status(uow_factory, binding.id) == (None, "")
        assert await _hold(session_factory, binding.id) is None
    else:
        assert await _desk_status(uow_factory, binding.id) == failing
        assert await _hold(session_factory, binding.id) is not None


@pytest.mark.parametrize(("run_delivery_loop", "pushed"), [(False, False), (True, True)], ids=["off pushes nothing on its own", "on pushes on its own"])
async def test_the_delivery_loop_runs_only_when_asked_for(settings, uow_factory, django, redis_client, receiver, resolver, run_delivery_loop, pushed):
    app = create_app(settings, django_transport=django.transport, redis_client=redis_client, delivery_transport=receiver.transport, host_resolver=resolver, run_delivery_loop=run_delivery_loop)
    async with AsyncTestClient(app=app) as client:
        binding, key = await add_bot_desk(client, uow_factory, django, delivery_url=DELIVERY_URL)
        # A pending push, and nobody here asks for it to be sent.
        await bot_turn(client, uow_factory, binding, key, "tg-42", REPLY)
        for _ in range(30):
            if receiver.requests:
                break
            await asyncio.sleep(0.1)
    assert bool(receiver.requests) is pushed


async def test_the_loop_keeps_serving_other_desks_while_a_bot_hangs_and_shutdown_keeps_the_hung_rows(settings, bot_client, uow_factory, session_factory, django, redis_client, receiver, resolver):
    hanging, hanging_key = await add_bot_desk(bot_client, uow_factory, django, delivery_url=DELIVERY_URL)
    healthy, healthy_key = await add_bot_desk(bot_client, uow_factory, django, delivery_url=DELIVERY_URL)
    await _users(bot_client, uow_factory, hanging, hanging_key, 12, "tg-hanging")
    never = asyncio.Event()

    async def hang_one_desk(request):
        if json.loads(request.content)["binding_id"] == str(hanging.id):
            await never.wait()
        return httpx.Response(200)

    receiver.respond = hang_one_desk
    looping = create_app(
        settings, django_transport=django.transport, redis_client=redis_client, delivery_transport=receiver.transport, host_resolver=resolver
    )
    hanging_conversations = {row["conversation_id"] for row in await _rows(session_factory)}
    starting = utcnow()
    async with AsyncTestClient(app=looping):
        await _until(lambda: _sent_to(receiver, hanging) == DESK_SHARE)
        # Written while the hung pushes still wait on the bot: they go without waiting for them.
        await _users(bot_client, uow_factory, healthy, healthy_key, 3, "tg-healthy")
        await _until(lambda: _sent_to(receiver, healthy) == 3)
        await asyncio.sleep(1.5)  # a claim or two more: the hung desk's share stays used up
        assert _sent_to(receiver, hanging) == DESK_SHARE
        stopping = utcnow()
    # The healthy desk's rows are gone; every row of the hung desk is still there.
    rows = await _rows(session_factory)
    assert len(rows) == 12 and {row["conversation_id"] for row in rows} == hanging_conversations
    pushed = [row for row in rows if row["attempts"] == 1]
    # Still the claim's full lease, not a retry's backoff nor the bare push timeout: sent again
    # LEASE after a claim made while the loop ran.
    assert len(pushed) == DESK_SHARE
    assert all(starting + LEASE <= row["next_attempt_at"] <= stopping + LEASE for row in pushed)


class _HeldFailure:
    """The bot holds the push until `release` is set, then answers 500."""

    def __init__(self):
        self.entered, self.release = asyncio.Event(), asyncio.Event()

    async def __call__(self, request):
        self.entered.set()
        await self.release.wait()
        return httpx.Response(500)


@pytest.mark.parametrize("change", [_clear_the_url, _remove_the_key, _move_the_url, _recreate_the_key], ids=["clearing the URL", "removing the key", "moving the URL", "recreating the key"])
async def test_a_push_answered_after_the_desk_stopped_pushing_marks_nothing(bot_client, desk, uow_factory, session_factory, django, receiver, change):
    binding, key = desk
    await bot_turn(bot_client, uow_factory, binding, key, "tg-42", REPLY)
    held = _HeldFailure()
    receiver.respond = held
    pushing = asyncio.create_task(_pass(bot_client))
    await asyncio.wait_for(held.entered.wait(), 5)
    await change(bot_client, f"{OPERATOR}/bindings/{binding.id}", django, binding)
    held.release.set()
    await asyncio.wait_for(pushing, 5)
    # The failure was the setup's that is gone: the desk shows none and is not held.
    assert await _desk_status(uow_factory, binding.id) == (None, "")
    assert await _hold(session_factory, binding.id) is None
