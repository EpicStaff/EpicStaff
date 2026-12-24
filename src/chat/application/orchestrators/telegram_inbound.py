"""Telegram's updates to a desk's webhook: who may post them, and what each one becomes.

An update is a message of the desk's bot conversations, as the bot API takes one: the chat id
is the user's `chat_user_id`, and every check of the bot API applies (the desk's state, the
length limit, the rate limit, the queue while a run is in flight).
"""

from collections.abc import Callable
from uuid import UUID

from domain.allowed_senders import is_allowed_sender
from domain.enums import BotSourceMode, Channel, Mode
from domain.errors import (
    ChatError,
    InvalidTelegramSecretError,
    RateLimitedError,
    SenderNotAllowedError,
)
from domain.telegram import (
    TELEGRAM_NETWORKS,
    TelegramTap,
    TelegramText,
    parse_update,
    secret_matches,
    tap_answer,
)
from loguru import logger

from application.orchestrators.conversation import ConversationOrchestrator
from application.ports import AbstractUnitOfWork

# What a tap on a button no longer in play shows the user (Telegram's toast).
STALE_BUTTON_TEXT = "This button is no longer active."
# What the chat is told of each message or tap over the desk's rate limit.
RATE_LIMITED_TEXT = "Too many messages. Try again in {retry_after} s."
SENDER_NOT_TELEGRAM = "This address is not one Telegram posts updates from."


class TelegramGate:
    """Lets Telegram into a desk's webhook, before the update is read."""

    def __init__(self, uow_factory: Callable[[], AbstractUnitOfWork]):
        self._uow = uow_factory

    async def admit(self, binding_id: UUID, secret: str | None, caller_address: str) -> None:
        """Check the webhook secret, then that the caller is in Telegram's networks.

        The secret comes first, so a caller without it learns nothing about the desk. The
        desk's secret is taken, and so is the one a reconnect of its bot registered without
        storing it (`TelegramConnector.connect`): once its caller is admitted, that one becomes
        the desk's secret and the old one is refused from then on.

        Raises:
            InvalidTelegramSecretError: No secret, a wrong one, an unknown desk or a desk
                without Telegram; all alike.
            SenderNotAllowedError: The caller is outside Telegram's networks.
        """
        async with self._uow() as uow:
            binding = await uow.bindings.get(binding_id)
        if binding is None:
            raise InvalidTelegramSecretError()
        pending = secret_matches(binding.telegram_pending_secret_hash, secret)
        if not pending and not secret_matches(binding.telegram_secret_hash, secret):
            raise InvalidTelegramSecretError()
        if not is_allowed_sender(BotSourceMode.LIST, TELEGRAM_NETWORKS, caller_address):
            # Only a caller holding the desk's secret gets here, so strangers cannot flood the
            # log; the secret and the update stay out of it.
            logger.warning(
                "Telegram update for desk {} refused: caller address {} is outside Telegram's "
                "networks. Behind a tunnel or load balancer, add the proxy's address to "
                "NGINX_TRUSTED_PROXIES.",
                binding_id,
                caller_address,
            )
            raise SenderNotAllowedError(SENDER_NOT_TELEGRAM)
        if pending:
            # Telegram took the reconnect's webhook: from now on it presents only this secret.
            async with self._uow() as uow:
                await uow.bindings.promote_telegram_pending_secret(
                    binding_id, binding.telegram_pending_secret_hash
                )
                await uow.commit()


class TelegramInbound:
    """Turns an admitted update into the desk's bot conversation's next step.

    Never refuses: Telegram sends any update it got no 2xx for again, and holds the bot's later
    updates behind it. A message the desk does not take is dropped and logged. Only a refusal
    over the rate limit is told to the chat (`RATE_LIMITED_TEXT`), every time, since that one
    the user can act on; the others (paused, broken, too long) tell the user nothing.

    The notice is the webhook's own answer, a Bot API call Telegram makes on the bot's behalf:
    it needs no token, no call of ours and nothing stored. It is best effort, as Telegram does
    not tell us whether that call failed.
    """

    def __init__(
        self,
        uow_factory: Callable[[], AbstractUnitOfWork],
        *,
        conversations: ConversationOrchestrator,
    ):
        self._uow = uow_factory
        self._conversations = conversations

    async def handle(self, binding_id: UUID, update: object) -> dict:
        """Apply the update; returns the webhook's answer body.

        A message, `/start` included, is submitted as the chat's (`submit_from_bot`) to its
        open conversation. A tap on a button of the chat's latest bot reply is submitted as the
        widget submits one; the answer is then `answerCallbackQuery`, with a notice when the
        button is no longer in play. Anything else is ignored. A message or tap over the rate
        limit is not stored; the answer tells the chat when to try again: a `sendMessage` for a
        message, the `answerCallbackQuery`'s toast for a tap.
        """
        parsed = parse_update(update) if isinstance(update, dict) else None
        if isinstance(parsed, TelegramText):
            return await self._message(binding_id, parsed)
        if isinstance(parsed, TelegramTap):
            return await self._tap(binding_id, parsed)
        return {}

    async def _message(self, binding_id: UUID, message: TelegramText) -> dict:
        try:
            await self._conversations.submit_from_bot(binding_id, message.chat_id, message.content)
        except ChatError as error:
            notice = self._not_taken(binding_id, message.chat_id, error)
            if notice is not None:
                # Plain text, no parse_mode: the notice has no markup to render.
                return {"method": "sendMessage", "chat_id": message.chat_id, "text": notice}
        return {}

    async def _tap(self, binding_id: UUID, tap: TelegramTap) -> dict:
        answer = {"method": "answerCallbackQuery", "callback_query_id": tap.callback_query_id}
        tapped = await self._tapped(binding_id, tap)
        if tapped is None:
            return {**answer, "text": STALE_BUTTON_TEXT}
        content, action = tapped
        try:
            await self._conversations.submit_from_bot(
                binding_id, tap.chat_id, content, action=action
            )
        except ChatError as error:
            notice = self._not_taken(binding_id, tap.chat_id, error)
            if notice is not None:
                return {**answer, "text": notice}
        return answer

    @staticmethod
    def _not_taken(binding_id: UUID, chat_id: str, error: ChatError) -> str | None:
        """Log the refusal; returns what the chat is told of it, None when nothing."""
        logger.info(
            "Telegram update for desk {} from chat {} not taken: {}",
            binding_id,
            chat_id,
            error.code,
        )
        if isinstance(error, RateLimitedError):
            return RATE_LIMITED_TEXT.format(retry_after=error.retry_after)
        return None

    async def _tapped(self, binding_id: UUID, tap: TelegramTap) -> tuple[str, dict | None] | None:
        """The (content, action) the tap answers with; None when its button is not in play.

        In play: a button of the newest message of the chat's open conversation on this desk,
        while the bot answers it, as the widget lets only its latest reply be tapped.
        """
        if tap.target is None:
            return None
        message_id, index = tap.target
        async with self._uow() as uow:
            conversation = await uow.conversations.get_open_by_subject(
                binding_id, tap.chat_id, channel=Channel.BOT
            )
            if conversation is None or conversation.mode != Mode.BOT:
                return None
            latest = await uow.messages.latest(conversation.id)
        if latest is None or latest.id != message_id:
            return None
        return tap_answer(latest.actions, index)
