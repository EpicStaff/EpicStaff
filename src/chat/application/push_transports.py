"""The wires a desk's pushes go out on: signed HTTP to the desk's own bot, or Telegram.

The deliverer (`orchestrators.delivery.Deliverer`) picks one per desk and settles the row from
the `PushOutcome`; claiming, ordering, leases, backoff and the desk's status stay its own.
"""

import asyncio
import hashlib
import hmac
import json
import time
from uuid import UUID

from domain.models import Binding, Delivery
from domain.telegram import TOKEN_REJECTED_STATUSES, send_message_bodies
from loguru import logger

from application.ports import (
    AbstractCipher,
    AbstractDeliverySender,
    AbstractPushTransport,
    AbstractTelegramApi,
    PushFailure,
    PushOutcome,
    PushResponse,
    TelegramApiResult,
)

DELIVERY_ID_HEADER = "X-Chat-Delivery-Id"
SIGNATURE_HEADER = "X-Chat-Signature"
# A bot may be slow or briefly gone: these answers are tried again; any other 4xx is final.
RETRIED_CLIENT_ERRORS = frozenset({408, 429})
# The desk's `delivery_last_error` while Telegram refuses the desk's bot token (401, 404).
TELEGRAM_TOKEN_REJECTED = "telegram_token_rejected"
# Telegram's refusals of one chat (the user blocked the bot, the chat is gone, the message is
# malformed for it): the push is dropped and counts as answered, since one user is no desk failure.
TELEGRAM_CHAT_REFUSALS = frozenset({400, 403})
# Telegram's answer to a request it finds malformed, the inline keyboard included (a link it will
# not take as a button's URL, say).
TELEGRAM_BAD_REQUEST = 400


def signature(bot_key: str, timestamp: int, body: bytes) -> str:
    """The `X-Chat-Signature` value: `t=<timestamp>,v1=<hex HMAC-SHA256 of "<t>." + body>`.

    Keyed with the desk's bot key; the bot recomputes it over the raw body it received.
    """
    digest = hmac.new(bot_key.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={digest.hexdigest()}"


class SignedHttpTransport(AbstractPushTransport):
    """Pushes the row's payload as JSON to the desk's delivery URL, signed with its bot key.

    2xx is done; a 4xx other than 408 and 429 is refused for good (done, with the error); any
    other answer, or none, is tried again.
    """

    def __init__(self, sender: AbstractDeliverySender, cipher: AbstractCipher):
        self._sender = sender
        self._cipher = cipher

    async def push(self, delivery: Delivery, desk: Binding) -> PushOutcome:
        bot_key = self._cipher.decrypt(desk.bot_key_encrypted)
        body = json.dumps(delivery.payload, separators=(",", ":"), ensure_ascii=False).encode()
        headers = {
            "Content-Type": "application/json",
            DELIVERY_ID_HEADER: str(delivery.id),
            # The time of this attempt: a retry is signed anew.
            SIGNATURE_HEADER: signature(bot_key, int(time.time()), body),
        }
        return _signed_http_outcome(await self._sender.send(desk.delivery_url, body, headers))


def _signed_http_outcome(response: PushResponse) -> PushOutcome:
    status = response.status_code
    if status is None:
        return PushOutcome(done=False, error=response.failure.value)
    if 200 <= status < 300:
        return PushOutcome(done=True, error=None)
    refused = 400 <= status < 500 and status not in RETRIED_CLIENT_ERRORS
    return PushOutcome(done=refused, error=f"HTTP {status}")


class TelegramTransport(AbstractPushTransport):
    """Sends a pushed message to the Telegram chat of its conversation, as the desk's bot.

    Only `message.created` rows carry anything for Telegram (`Binding.pushes_type`); any other
    is done unsent. The message is rendered by `domain.telegram.send_message_bodies`, one
    `sendMessage` per part, the parts in order within the one push time limit; a retry starts
    at the first part not yet delivered. Telegram's answers settle the row:

    - 2xx: the part is delivered, and the push once every part is.
    - 400 to the part carrying the inline keyboard: sent once more without it, so the text
      reaches the user though the buttons do not; that answer then settles the part.
    - 400 and 403 (no such chat, the user blocked the bot): dropped, and counted as answered.
    - 401 and 404 (the token no longer works): tried again, the desk shows `telegram_token_rejected`.
    - 429: tried again no sooner than Telegram's `retry_after`.
    - Any other 4xx: dropped, the desk shows `HTTP <status>`.
    - Anything else (3xx, 5xx, a 2xx saying `ok: false`, no answer): tried again.
    """

    def __init__(self, api: AbstractTelegramApi, cipher: AbstractCipher, *, timeout_seconds: float):
        self._api = api
        self._cipher = cipher
        self._timeout = timeout_seconds

    async def push(self, delivery: Delivery, desk: Binding) -> PushOutcome:
        token = self._cipher.decrypt(desk.telegram_token_encrypted)
        message = delivery.payload["data"].get("message")
        if message is None:
            return PushOutcome(done=True, error=None, parts_sent=delivery.parts_sent)
        bodies = send_message_bodies(
            delivery.payload["chat_user_id"],
            UUID(message["id"]),
            message["content"],
            message["actions"],
            # Only an operator's message carries a name (`events.push_data`).
            sender_name=message.get("visible_name"),
        )
        sent = delivery.parts_sent
        try:
            async with asyncio.timeout(self._timeout):
                for body in bodies[sent:]:
                    result = await self._send(token, body, delivery, desk)
                    if not result.ok:
                        return self._failed(result, delivery, desk, sent)
                    sent += 1
        except TimeoutError:
            return PushOutcome(done=False, error=PushFailure.TIMEOUT.value, parts_sent=sent)
        return PushOutcome(done=True, error=None, parts_sent=sent)

    async def _send(
        self, token: str, body: dict, delivery: Delivery, desk: Binding
    ) -> TelegramApiResult:
        """Send one part; a part whose keyboard Telegram refuses goes again as text alone.

        Telegram answers a button it will not take with 400 for the whole message; the
        keyboard is built from the flow's actions, so the chat's own rendering must not cost
        the user the reply.
        """
        result = await self._api.call(token, "sendMessage", body)
        if result.status != TELEGRAM_BAD_REQUEST or "reply_markup" not in body:
            return result
        logger.info(
            "Telegram refused the buttons of push {} of desk {}; sending its text without them",
            delivery.id,
            desk.id,
        )
        text_only = {key: value for key, value in body.items() if key != "reply_markup"}
        return await self._api.call(token, "sendMessage", text_only)

    @staticmethod
    def _failed(
        result: TelegramApiResult, delivery: Delivery, desk: Binding, sent: int
    ) -> PushOutcome:
        status = result.status
        if status is None:
            return PushOutcome(done=False, error=result.failure.value, parts_sent=sent)
        if status in TELEGRAM_CHAT_REFUSALS:
            logger.info(
                "Telegram refused push {} of desk {} for its chat with HTTP {}; dropped",
                delivery.id,
                desk.id,
                status,
            )
            return PushOutcome(done=True, error=None, parts_sent=sent)
        if status in TOKEN_REJECTED_STATUSES:
            return PushOutcome(done=False, error=TELEGRAM_TOKEN_REJECTED, parts_sent=sent)
        if 400 <= status < 500 and status != 429:
            # Refused for good, as the signed transport refuses: another try would get the same.
            return PushOutcome(done=True, error=f"HTTP {status}", parts_sent=sent)
        return PushOutcome(
            done=False, error=f"HTTP {status}", retry_after=result.retry_after, parts_sent=sent
        )
