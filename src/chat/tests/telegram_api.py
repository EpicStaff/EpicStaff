"""A fake Telegram Bot API and helpers for desks connected to Telegram: connect a desk as its
owner would, post the updates Telegram would send to its webhook, and finish their runs."""

import contextlib
import hashlib
import inspect
import itertools
import json
import re
import time
from collections.abc import Callable
from uuid import UUID

import httpx
from application.orchestrators.telegram import TelegramConnector
from infrastructure.crypto.cipher import FernetCipher
from infrastructure.django.client import DjangoClient
from infrastructure.telegram.client import HttpTelegramApi
from litestar.testing import AsyncTestClient
from main import create_app
from sqlalchemy import text
from tests.bot_api import KEY_HOLDER, add_bot_desk, finish_run
from tests.errors import first_error

OPERATOR = "/chat/operator/v1"
TELEGRAM_HOST = "api.telegram.org"
# An address Telegram's webhooks accept: https on the default port.
PUBLIC_BASE_URL = "https://chat.example.com"
SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"
# Tokens in @BotFather's format; the fake knows both bots.
BOT_TOKEN = "111:AAH9f8Kq2c7XvYbN4pLmR1sT6uW0zEjDdQo"
BOT_ID, BOT_USERNAME = 111, "desk_bot"
OTHER_BOT_TOKEN = "222:BBx0Lm4Rt7Yu2Io9Pa5Sd1Fg6Hj3Kl8ZxCv"
OTHER_BOT_ID, OTHER_BOT_USERNAME = 222, "other_bot"
# Inside 149.154.160.0/20, one of Telegram's webhook networks.
TELEGRAM_ADDRESS = "149.154.167.5"
# A trusted proxy (CHAT_TRUSTED_PROXIES in the tests): X-Forwarded-For names the caller behind it.
PROXY = ("10.0.0.2", 50000)


def updates_path(binding_id) -> str:
    return f"/chat/telegram/v1/bindings/{binding_id}/updates"


def webhook_url(binding_id) -> str:
    """The desk's webhook URL as the chat registers it with Telegram."""
    return PUBLIC_BASE_URL + updates_path(binding_id)


def telegram_ok(result) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


def telegram_error(status: int, description: str = "Bad Request", retry_after: int | None = None) -> httpx.Response:
    body = {"ok": False, "error_code": status, "description": description}
    if retry_after is not None:
        body["parameters"] = {"retry_after": retry_after}
    return httpx.Response(status, json=body)


class FakeTelegram:
    """api.telegram.org for the bots in `bots`: records every call and answers like Telegram.

    `webhooks` holds each token's registered URL (what getWebhookInfo answers; setWebhook and
    deleteWebhook change it). `respond[method]` replaces the answer of one method: a function of
    the request returning a response (may be async, may raise an httpx error).
    """

    def __init__(self):
        self.bots: dict[str, dict] = {
            BOT_TOKEN: {"id": BOT_ID, "is_bot": True, "first_name": "Desk", "username": BOT_USERNAME},
            OTHER_BOT_TOKEN: {"id": OTHER_BOT_ID, "is_bot": True, "first_name": "Other", "username": OTHER_BOT_USERNAME},
        }
        self.webhooks: dict[str, str] = {}
        self.requests: list[httpx.Request] = []
        self.respond: dict[str, Callable] = {}
        self._message_ids = itertools.count(1)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        self.requests.append(request)
        match = re.fullmatch(r"/bot([^/]+)/(\w+)", request.url.path)
        if request.url.host != TELEGRAM_HOST or match is None:
            return telegram_error(404, "Not Found")
        token, method = match.groups()
        if method in self.respond:
            response = self.respond[method](request)
            return await response if inspect.isawaitable(response) else response
        bot = self.bots.get(token)
        if bot is None:
            return telegram_error(401, "Unauthorized")
        body = json.loads(request.content) if request.content else {}
        if method == "getMe":
            return telegram_ok(bot)
        if method == "getWebhookInfo":
            return telegram_ok({"url": self.webhooks.get(token, ""), "has_custom_certificate": False, "pending_update_count": 0})
        if method == "setWebhook":
            self.webhooks[token] = body["url"]
            return telegram_ok(True)
        if method == "deleteWebhook":
            self.webhooks[token] = ""
            return telegram_ok(True)
        if method == "sendMessage":
            chat = {"id": int(body["chat_id"]), "type": "private"}
            return telegram_ok({"message_id": next(self._message_ids), "date": int(time.time()), "chat": chat, "text": body["text"]})
        return telegram_error(404, "Not Found")

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    @property
    def methods(self) -> list[str]:
        """The Bot API method of every call, in order."""
        return [request.url.path.rsplit("/", 1)[-1] for request in self.requests]

    def calls(self, method: str) -> list[dict]:
        """The JSON body of every call of `method`, in order."""
        return [
            json.loads(request.content) if request.content else {}
            for request in self.requests
            if request.url.path.rsplit("/", 1)[-1] == method
        ]

    @property
    def secret(self) -> str:
        """The secret_token of the latest setWebhook: what Telegram presents on every update."""
        return self.calls("setWebhook")[-1]["secret_token"]


def telegram_app(settings, django, redis_client, telegram: FakeTelegram, base_url: str = PUBLIC_BASE_URL) -> AsyncTestClient:
    """The app on `base_url`, calling `telegram` for the Bot API; delivery rounds run only when a test asks."""
    configured = settings.model_copy(update={"CHAT_PUBLIC_BASE_URL": base_url})
    app = create_app(configured, django_transport=django.transport, redis_client=redis_client, telegram_transport=telegram.transport, run_delivery_loop=False)
    return AsyncTestClient(app=app)


@contextlib.asynccontextmanager
async def telegram_connector(settings, uow_factory, django, telegram: FakeTelegram):
    """A TelegramConnector as the app builds one, calling `telegram` for the Bot API, for an
    orchestrator built outside the app."""
    api = HttpTelegramApi(timeout_seconds=5, transport=telegram.transport)
    user_actions = DjangoClient(settings, transport=django.transport)
    try:
        yield TelegramConnector(uow_factory, api=api, cipher=FernetCipher(settings.CHAT_ENCRYPTION_KEY), user_actions=user_actions, public_base_url=PUBLIC_BASE_URL)
    finally:
        await api.aclose()
        await user_actions.aclose()


def owner_headers(django, org_id: int = 1) -> dict:
    """An operator with chats:update in `org_id`: the desk's owner who connects it."""
    holder = django.users.setdefault(KEY_HOLDER, {"active": True, "user_id": 90, "email": "keys@x", "scopes": [], "org_ids": [1, 2], "is_superadmin": False})
    if org_id not in holder["org_ids"]:
        holder["org_ids"].append(org_id)
    django.permissions.setdefault((KEY_HOLDER, org_id), {"chats": ["read", "update"]})
    return {"Authorization": f"Bearer {KEY_HOLDER}", "X-Organization-Id": str(org_id)}


async def connect(client, django, binding, token: str = BOT_TOKEN, *, replace_webhook: bool | None = None, headers: dict | None = None):
    body = {"bot_token": token}
    if replace_webhook is not None:
        body["replace_webhook"] = replace_webhook
    return await client.post(f"{OPERATOR}/bindings/{binding.id}/telegram", json=body, headers=headers or owner_headers(django, binding.org_id))


async def disconnect(client, django, binding, *, headers: dict | None = None):
    return await client.delete(f"{OPERATOR}/bindings/{binding.id}/telegram", headers=headers or owner_headers(django, binding.org_id))


async def add_telegram_desk(client, uow_factory, django, telegram: FakeTelegram, token: str = BOT_TOKEN, **overrides):
    """A live desk on graph 5 without a bot key, connected to the bot of `token` as its owner would.

    Returns the desk and the webhook secret Telegram was given.
    """
    binding, _ = await add_bot_desk(client, uow_factory, django, with_key=False, **overrides)
    response = await connect(client, django, binding, token)
    assert response.status_code == 200, response.text
    return binding, telegram.secret


async def reconnect_answer_lost(client, django, binding, telegram: FakeTelegram, token: str = BOT_TOKEN) -> str:
    """Connect `binding` to the bot of `token` again, with Telegram taking the new webhook but its
    answer to `setWebhook` lost on the way back; the connect answers 502.

    Returns the new secret: the one Telegram now presents on every update.
    """

    def take_the_webhook_and_lose_the_answer(request):
        telegram.webhooks[token] = json.loads(request.content)["url"]
        raise httpx.ReadTimeout("answer lost", request=request)

    telegram.respond["setWebhook"] = take_the_webhook_and_lose_the_answer
    try:
        response = await connect(client, django, binding, token)
    finally:
        del telegram.respond["setWebhook"]
    assert (response.status_code, first_error(response)["code"]) == (502, "telegram_unavailable"), response.text
    return telegram.secret


def stored_form(secret: str) -> str:
    """A webhook secret as the desk stores it: its SHA-256, hex."""
    return hashlib.sha256(secret.encode()).hexdigest()


async def secret_hashes(session_factory, binding_id) -> tuple[str | None, str | None]:
    """The desk's stored webhook secret hash and its pending one."""
    async with session_factory() as session:
        return tuple(
            (
                await session.execute(
                    text("SELECT telegram_secret_hash, telegram_pending_secret_hash FROM binding WHERE id = :id"),
                    {"id": binding_id},
                )
            ).one()
        )



async def pending_secret_encrypted(session_factory, binding_id) -> str | None:
    """The desk's pending webhook secret as stored: encrypted."""
    async with session_factory() as session:
        return await session.scalar(text("SELECT telegram_pending_secret_encrypted FROM binding WHERE id = :id"), {"id": binding_id})

_update_ids = itertools.count(1000)


def message_update(chat_id: int = 42, text: str | None = None, *, chat_type: str = "private", kind: str = "message", **message_fields) -> dict:
    """An update carrying a message from `chat_id` (`kind` "edited_message" for an edit)."""
    message = {
        "message_id": next(_update_ids),
        "date": int(time.time()),
        "chat": {"id": chat_id, "type": chat_type, "first_name": "Ann"},
        "from": {"id": chat_id, "is_bot": False, "first_name": "Ann"},
        **message_fields,
    }
    if text is not None:
        message["text"] = text
    return {"update_id": next(_update_ids), kind: message}


def callback_update(chat_id: int, data: str, *, query_id: str = "cbq-1") -> dict:
    """A tap on an inline button of a message in `chat_id`'s chat."""
    return {
        "update_id": next(_update_ids),
        "callback_query": {
            "id": query_id,
            "from": {"id": chat_id, "is_bot": False, "first_name": "Ann"},
            "chat_instance": "-1",
            "data": data,
            "message": {"message_id": 7, "date": int(time.time()), "chat": {"id": chat_id, "type": "private"}, "text": "Pick one"},
        },
    }


async def post_update(client, binding_id, secret: str | None, update: dict | bytes, *, sender: str = TELEGRAM_ADDRESS) -> httpx.Response:
    """Telegram's POST of `update` to the desk's webhook, from `sender` behind the trusted proxy.

    `update` as bytes is sent as the raw JSON body, for a body that is not valid JSON.
    """
    headers = {"X-Forwarded-For": sender}
    if secret is not None:
        headers[SECRET_HEADER] = secret
    if isinstance(update, bytes):
        body = {"content": update, "headers": {**headers, "Content-Type": "application/json"}}
    else:
        body = {"json": update, "headers": headers}
    transport = httpx.ASGITransport(app=client.app, client=PROXY)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver.local") as telegram:
        return await telegram.post(updates_path(binding_id), **body)


async def open_conversation_id(session_factory, binding_id, chat_id: int = 42) -> UUID | None:
    """The chat's open bot conversation on the desk."""
    async with session_factory() as session:
        return await session.scalar(
            text("SELECT id FROM conversation WHERE binding_id = :binding AND channel = 'bot' AND subject = :subject AND closed_at IS NULL"),
            {"binding": binding_id, "subject": str(chat_id)},
        )


async def telegram_turn(client, uow_factory, session_factory, binding, secret: str, chat_id: int, result: dict, content: str = "hi", *, status: str = "end") -> UUID:
    """The Telegram user writes `content` and the flow answers with `result`; returns the conversation id."""
    response = await post_update(client, binding.id, secret, message_update(chat_id, content))
    assert response.status_code == 200, response.text
    conversation_id = await open_conversation_id(session_factory, binding.id, chat_id)
    assert conversation_id is not None, "the update opened no conversation"
    assert await finish_run(client, uow_factory, conversation_id, result, status=status) == {"result": "applied"}
    return conversation_id
