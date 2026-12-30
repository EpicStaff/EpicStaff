"""Fakes and helpers for the desk bot API: a desk with a bot key, the bot's calls, finished runs,
a fake host resolver and a receiver for the pushes."""

import asyncio
import inspect
import json
import socket
from dataclasses import fields
from uuid import UUID

import httpx
from domain.models import Binding
from tests.factories import make_binding
from tests.infrastructure.test_django_client import CHAT_FLOW
from tests.integration.test_callback_endpoint import CALLBACKS, _payload, _signed

SERVER = "/chat/server/v1"
DELIVERY_HOST = "bot.example.com"
DELIVERY_URL = f"https://{DELIVERY_HOST}/hooks/chat"
# A global address (example.com's): the only kind a push may go to.
PUBLIC_ADDRESS = "93.184.216.34"
# An operator who may change desks in every org the tests use; the bot key comes through them.
KEY_HOLDER = "bot-key-holder"
# What connecting a desk to a bot takes: changing the desk, and using the secret holding the token.
KEY_HOLDER_PERMISSIONS = {"chats": ["read", "update"], "secrets": ["use"]}


async def create_bot_key(client, django, binding) -> str:
    """Create or replace the desk's bot key as an operator would, and return it (it is shown once).

    The only way a test gives a desk its key.
    """
    holder = django.users.setdefault(KEY_HOLDER, {"active": True, "user_id": 90, "email": "keys@x", "scopes": [], "org_ids": [1, 2], "is_superadmin": False})
    if binding.org_id not in holder["org_ids"]:
        holder["org_ids"].append(binding.org_id)
    django.permissions.setdefault((KEY_HOLDER, binding.org_id), KEY_HOLDER_PERMISSIONS)
    response = await client.post(
        f"/chat/operator/v1/bindings/{binding.id}/bot-key",
        headers={"Authorization": f"Bearer {KEY_HOLDER}", "X-Organization-Id": str(binding.org_id)},
    )
    assert response.status_code == 200, response.text
    return response.json()["bot_key"]


async def add_bot_desk(client, uow_factory, django, *, with_key: bool = True, delivery_url: str = "", org_id: int = 1, **overrides):
    """A live desk of `org_id` on graph 5 with a bot key (unless `with_key` is False) and `delivery_url`.

    Graph 5 is org 1's: a desk of another org only pushes rows a test writes itself (`bot_turn`
    starts runs on org 1's flow).

    Returns the desk and its key (None without one).
    """
    django.graphs[5] = CHAT_FLOW
    # The bot API's desk fields are set after construction, so the helper builds either schema.
    declared = {field.name for field in fields(Binding)}
    binding = make_binding(org_id=org_id, graph_id=5, **{name: value for name, value in overrides.items() if name in declared})
    for name, value in {**overrides, "delivery_url": delivery_url}.items():
        setattr(binding, name, value)
    async with uow_factory() as uow:
        await uow.bindings.add(binding)
        await uow.commit()
    return binding, (await create_bot_key(client, django, binding) if with_key else None)


def bot_headers(key: str | None) -> dict:
    return {"Authorization": f"Bearer {key}"} if key else {}


def messages_url(binding_id) -> str:
    return f"{SERVER}/bindings/{binding_id}/messages"


def end_url(binding_id) -> str:
    return f"{SERVER}/bindings/{binding_id}/conversations/end"


async def post_message(client, binding, key, chat_user_id="tg-42", content="hi", **body_fields):
    body = {"chat_user_id": chat_user_id, "content": content, **body_fields}
    return await client.post(messages_url(binding.id), json=body, headers=bot_headers(key))


async def signed_callback(uow_factory, conversation_id, result: dict | None = None, *, status="end") -> tuple[str, bytes, dict]:
    """Django's signed callback for the conversation's run in flight: its URL, body and headers."""
    async with uow_factory() as uow:
        run_id = (await uow.conversations.get(UUID(str(conversation_id)))).active_run_id
        receipt = await uow.receipts.get(run_id)
    payload = _payload(status=status, result=result if result is not None else {"reply": "Noted"}, session_id=receipt.session_id)
    body, headers = _signed(receipt.secret, payload, session_id=receipt.session_id)
    return f"{CALLBACKS}/{run_id}", body, headers


async def finish_run(client, uow_factory, conversation_id, result: dict | None = None, *, status="end") -> dict:
    """Post Django's signed callback for the conversation's run in flight; returns the callback's answer."""
    url, body, headers = await signed_callback(uow_factory, conversation_id, result, status=status)
    response = await client.post(url, content=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def bot_turn(client, uow_factory, binding, key, chat_user_id, result: dict, content="hi") -> str:
    """The bot posts the user's message and the flow answers with `result`; returns the conversation id."""
    sent = await post_message(client, binding, key, chat_user_id, content)
    assert sent.status_code == 202 and sent.json()["state"] == "processing", sent.text
    conversation_id = sent.json()["conversation_id"]
    assert await finish_run(client, uow_factory, conversation_id, result) == {"result": "applied"}
    return conversation_id


# An operator with every chats action and flows:read in org 1.
DESK_ADMIN = "desk-admin"


def desk_admin(django) -> dict:
    """Register the desk admin with the fake EpicStaff; returns their operator API headers."""
    django.users[DESK_ADMIN] = {"active": True, "user_id": 91, "email": "admin@x", "scopes": [], "org_ids": [1], "is_superadmin": False}
    django.permissions[(DESK_ADMIN, 1)] = {"chats": ["create", "read", "update", "delete", "use"], "flows": ["read"]}
    return {"Authorization": f"Bearer {DESK_ADMIN}", "X-Organization-Id": "1"}


class FakeHostResolver:
    """Answers each host from `answers`; any other host does not resolve."""

    def __init__(self, answers: dict[str, list[str]] | None = None):
        self.answers = dict(answers or {})

    async def resolve(self, host: str) -> list[str]:
        if host not in self.answers:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return list(self.answers[host])


class Receiver:
    """The bot's delivery endpoint: records every push and answers with `respond(request)`.

    `respond` may be async (to hold a push) and may raise an httpx error (a timeout, a refused
    connection). `events` logs ("start" | "end", delivery id) around each answer.
    """

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.events: list[tuple[str, str]] = []
        self.respond = lambda request: httpx.Response(200)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        delivery_id = request.headers.get("X-Chat-Delivery-Id", "")
        self.requests.append(request)
        self.events.append(("start", delivery_id))
        try:
            response = self.respond(request)
            if inspect.isawaitable(response):
                response = await response
            return response
        finally:
            self.events.append(("end", delivery_id))

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    @property
    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests]


class Gate:
    """A receiver answer that holds the push until `release` is set."""

    def __init__(self):
        self.entered, self.release = asyncio.Event(), asyncio.Event()

    async def __call__(self, request):
        self.entered.set()
        await self.release.wait()
        return httpx.Response(200)
