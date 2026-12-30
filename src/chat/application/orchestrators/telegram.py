"""Connecting a desk to a Telegram bot and disconnecting it: the operator side of the built-in
Telegram connector.

A desk's connects, disconnects and its delete run one at a time, under the desk's Telegram lock
(`lock_desk`), held from their first read under it to their commit: each one's Telegram calls
and its stored secret then belong together, whatever another does meanwhile. That lock is an
advisory one: a slow Telegram holds no desk row lock. It is never waited for: a second change
while one runs is refused at once (`TelegramChangeInProgressError`), so no request holds a
pooled connection waiting behind a slow Telegram. What Telegram's answers decided is checked
again under the row lock before it is stored.
"""

import secrets
from collections.abc import Callable
from uuid import UUID

from common.utils import utcnow
from domain.errors import (
    BotApiEnabledError,
    InvalidFieldError,
    NotFoundError,
    TelegramBotInUseError,
    TelegramChangeInProgressError,
    TelegramNeedsHttpsError,
    TelegramNotConnectedError,
    TelegramTokenRejectedError,
    TelegramUnavailableError,
    TelegramWebhookConflictError,
    UndecryptableError,
    UpstreamUnavailableError,
)
from domain.models import Binding
from domain.telegram import (
    ALLOWED_UPDATES,
    TOKEN_REJECTED_STATUSES,
    TelegramWebhookInfo,
    accepts_webhook_base,
    is_bot_token,
    parse_webhook_info,
    secret_hash,
)
from foundation.cryptographer import AbstractCryptographer, CryptographerError
from loguru import logger
from sqlalchemy.exc import SQLAlchemyError
from src.shared.models import UserAction

from application.ports import (
    AbstractCipher,
    AbstractSecretSource,
    AbstractTelegramApi,
    AbstractUnitOfWork,
    AbstractUserActionRecorder,
    CallerCredentials,
    DeskAction,
    TelegramApiResult,
)

# Where Telegram posts a desk's updates (`TelegramController`).
WEBHOOK_ENDPOINT = "{base}/chat/telegram/v1/bindings/{binding_id}/updates"
INVALID_TOKEN_MESSAGE = "This secret does not hold a bot token from @BotFather."


def new_webhook_secret() -> str:
    """The `secret_token` Telegram presents on every update: 43 characters it allows."""
    return secrets.token_urlsafe(32)


class TelegramConnector:
    """Owns a desk's Telegram connection: checks the bot, registers and removes the desk's
    webhook with Telegram, and stores or erases the connection."""

    def __init__(
        self,
        uow_factory: Callable[[], AbstractUnitOfWork],
        *,
        api: AbstractTelegramApi,
        cipher: AbstractCipher,
        secrets: AbstractSecretSource,
        transport_cryptographer: AbstractCryptographer,
        user_actions: AbstractUserActionRecorder,
        public_base_url: str,
    ):
        """`cipher` is for what the desk stores, `transport_cryptographer` for what `secrets`
        hands over; their keys are different ones."""
        self._uow = uow_factory
        self._api = api
        self._cipher = cipher
        self._secrets = secrets
        self._transport_cryptographer = transport_cryptographer
        self._user_actions = user_actions
        self._base_url = public_base_url.rstrip("/")

    def webhook_url(self, binding_id: UUID) -> str:
        """The address Telegram posts the desk's updates to, under CHAT_PUBLIC_BASE_URL."""
        return WEBHOOK_ENDPOINT.format(base=self._base_url, binding_id=binding_id)

    async def connect(
        self,
        binding_id: UUID,
        caller: CallerCredentials,
        secret_id: int,
        *,
        replace_webhook: bool,
    ) -> Binding:
        """Connect the desk to the bot whose token the caller's secret holds, replacing the bot
        it had, if any.

        The desk stores its own copy of the token: a later change of the secret does not reach
        it. EpicStaff is asked for the secret with no transaction and no lock open, so a slow
        answer holds neither a pooled connection nor the desk.

        Checks, in this order: the desk, the secret, the token's format, the public address, that no
        other Telegram change of the desk runs, the bot API, the token with Telegram (`getMe`), that
        no other connect of the bot runs, that no other desk has the bot, and the bot's current
        webhook (`getWebhookInfo`). Then registers the desk's webhook with a secret (`setWebhook`)
        and stores the encrypted token and the secret's hash, clearing any pending secret. Updates
        Telegram still holds are dropped unless the bot's webhook already was the desk's: those are
        the desk's own, delivered under the new secret.

        Reconnecting the same bot is no conflict: its webhook is already the desk's. Its secret
        is the desk's pending one when an earlier reconnect left one that decrypts, else a new
        one, committed as pending (hash and ciphertext) in a transaction of its own before
        `setWebhook`. Should Telegram take that webhook but its answer be lost, the desk keeps
        its old secret, the bot's first update with the pending one makes it the desk's
        (`TelegramGate.admit`), and a retried reconnect sends that same secret again, so
        Telegram and the desk agree whichever of the retries Telegram takes. A first connect
        or a switch to another bot gets a new secret and records none.

        A bot replaced by another has its webhook removed when it is still the desk's, and its
        replies still waiting to be sent are dropped; the same bot with a new token keeps them.
        The desk's push status and hold go with the connection they were about. Recorded as
        `updated`, never with the token or secret.

        Runs under the desk's Telegram lock, and from `getMe` on also under the bot's. A token
        or address that cannot connect is refused before either is taken. When the store fails
        (the desk gone, given a bot key, the bot taken, or the database), the webhook just set
        is removed again (best effort, when it is still the desk's) and the failure raised; a
        reconnect's webhook stays while the desk does, as its pending secret still admits it.

        Raises:
            NotFoundError: No such desk in the caller's org.
            InvalidTokenError: The caller's token is no longer valid.
            SecretUseForbiddenError: The caller may not use the org's secrets.
            UnknownSecretError: The caller's org has no such secret.
            UpstreamUnavailableError: EpicStaff gave no usable answer, or a value no configured
                SECRETS_TRANSPORT_KEY opens.
            InvalidFieldError: The secret's value is not in @BotFather's format; Telegram is not
                called.
            TelegramNeedsHttpsError: CHAT_PUBLIC_BASE_URL is no address Telegram posts to.
            TelegramChangeInProgressError: Another Telegram change of the desk, its delete, or
                another desk's connect of the same bot is running; nothing is changed.
            BotApiEnabledError: The desk has a bot key.
            TelegramTokenRejectedError: Telegram knows no bot by this token.
            TelegramUnavailableError: Telegram gave no usable answer. The desk's connection is
                unchanged; a reconnect leaves its pending secret, which Telegram may hold.
            TelegramBotInUseError: Another desk, in any org, has the bot.
            TelegramWebhookConflictError: The bot sends its updates elsewhere and
                `replace_webhook` is false; nothing is changed.
        """
        async with self._uow() as uow:
            # The desk first, so an unknown desk answers 404 whatever the input; read without
            # the lock, which bad input then never takes.
            if await uow.bindings.get(binding_id, org_id=caller.org_id) is None:
                raise NotFoundError()
        bot_token = await self._secret_value(caller, secret_id)
        if not is_bot_token(bot_token):
            raise InvalidFieldError("secret_id", INVALID_TOKEN_MESSAGE)
        if not accepts_webhook_base(self._base_url):
            raise TelegramNeedsHttpsError()
        async with self._uow() as uow:
            binding = await self.lock_desk(uow, binding_id, caller.org_id)
            binding = await self._register(
                uow, binding, caller.org_id, bot_token, replace_webhook=replace_webhook
            )
        await self._record(caller.org_id, caller.user_id, binding)
        return binding

    async def reregister_webhook(self, binding_id: UUID, org_id: int, user_id: int) -> Binding:
        """Point the desk's bot at the desk's webhook again, with the token the desk stores,
        replacing whatever address the bot sends its updates to now.

        For a desk whose bot was taken over since it connected (a flow's Telegram trigger, a
        bridge, another service): a reconnect of the same bot with `replace_webhook`, so the
        same checks, locks, pending secret and failure handling as `connect` apply. Recorded as
        `updated`, never with the token or secret.

        Raises:
            NotFoundError: No such desk in `org_id`.
            TelegramChangeInProgressError: Another Telegram change of the desk, its delete, or
                another desk's connect of the same bot is running; nothing is changed.
            TelegramNotConnectedError: The desk has no Telegram bot.
            TelegramNeedsHttpsError: CHAT_PUBLIC_BASE_URL is no address Telegram posts to.
            TelegramTokenRejectedError: Telegram no longer takes the stored token, or no
                configured key decrypts it; connecting again with the bot's token is the remedy.
            TelegramUnavailableError: Telegram gave no usable answer; the desk keeps its
                connection and its pending secret, which Telegram may hold.
        """
        async with self._uow() as uow:
            # Under the desk's lock: a connect running meanwhile could otherwise switch the desk
            # to another bot between the read of the token and its use.
            binding = await self.lock_desk(uow, binding_id, org_id)
            if not binding.telegram_connected:
                raise TelegramNotConnectedError()
            if not accepts_webhook_base(self._base_url):
                raise TelegramNeedsHttpsError()
            bot_token = self._stored_token(binding)
            binding = await self._register(uow, binding, org_id, bot_token, replace_webhook=True)
        await self._record(org_id, user_id, binding)
        return binding

    async def webhook_info(self, binding_id: UUID, org_id: int) -> TelegramWebhookInfo:
        """Where the desk's bot sends its updates now, by Telegram's `getWebhookInfo`, and
        whether that is the desk's own webhook.

        Read-only and without the desk's lock: a Telegram change running meanwhile may make the
        answer stale at once, as any later change of the bot does.

        Raises:
            NotFoundError: No such desk in `org_id`.
            TelegramNotConnectedError: The desk has no Telegram bot.
            TelegramTokenRejectedError: Telegram no longer takes the stored token, or no
                configured key decrypts it.
            TelegramUnavailableError: Telegram gave no usable answer.
        """
        async with self._uow() as uow:
            binding = await uow.bindings.get(binding_id, org_id=org_id)
        if binding is None:
            raise NotFoundError()
        if not binding.telegram_connected:
            raise TelegramNotConnectedError()
        return await self._current_webhook(self._stored_token(binding), binding.id)

    async def _register(
        self,
        uow: AbstractUnitOfWork,
        binding: Binding,
        org_id: int,
        bot_token: str,
        *,
        replace_webhook: bool,
    ) -> Binding:
        """`connect` from the bot API check on, for a desk read under its lock in `uow`;
        commits and returns the stored desk."""
        if binding.bot_api_enabled:
            raise BotApiEnabledError()
        bot_id, bot_username = await self._bot(bot_token)
        # Two desks connecting one bot would each set its webhook; one of them would then
        # store a secret Telegram no longer sends.
        await self.lock_bot(uow, bot_id)
        await self._ensure_bot_free(uow, bot_id, binding)
        current = await self._current_webhook(bot_token, binding.id)
        if current.url and not current.points_here and not replace_webhook:
            raise TelegramWebhookConflictError(current.url)
        reconnects = binding.telegram_connected and binding.telegram_bot_id == bot_id
        if reconnects:
            # Telegram may take the webhook and its answer still be lost; the bot then posts
            # with the secret sent to a desk that stays connected. Only for the same bot: a
            # first connect leaves the desk unconnected, and another bot's updates belong to
            # chats the desk's stored token does not reach.
            secret = await self._reconnect_secret(binding)
        else:
            secret = new_webhook_secret()
        self._expect_ok(
            await self._api.call(
                bot_token,
                "setWebhook",
                {
                    "url": self.webhook_url(binding.id),
                    "secret_token": secret,
                    "allowed_updates": ALLOWED_UPDATES,
                    # Updates Telegram holds for the desk's own webhook are its customers'
                    # unread messages (held while deliveries failed); they go out under the new
                    # secret. Those held for another address, or for none, are not the desk's.
                    "drop_pending_updates": not current.points_here,
                },
            )
        )
        if binding.telegram_connected and binding.telegram_bot_id != bot_id:
            # The desk switches bots: the old one would keep posting here under a dead
            # secret. Removed before the commit, while the desk's lock keeps its next
            # connect from setting that webhook again in between.
            await self.release_webhook(binding.telegram_token_encrypted, binding.id)
        try:
            return await self._store_connection(
                uow, binding.id, org_id, bot_token, secret, bot_id, bot_username
            )
        except (
            NotFoundError,
            BotApiEnabledError,
            TelegramBotInUseError,
            SQLAlchemyError,
        ) as error:
            # Nothing was stored: the webhook just set would post to a desk that does not
            # take it. A reconnect's desk still takes it, through the pending secret, so
            # its webhook stays unless the desk is gone.
            if not reconnects or isinstance(error, NotFoundError):
                await self._remove_webhook(bot_token, binding.id)
            raise

    async def _secret_value(self, caller: CallerCredentials, secret_id: int) -> str:
        """The secret's value in the clear; never logged."""
        sealed_value = await self._secrets.sealed_value(caller, secret_id)
        try:
            return self._transport_cryptographer.decrypt(sealed_value)
        except CryptographerError as error:
            logger.error(
                "No configured SECRETS_TRANSPORT_KEY opens secret {}; the chat service and "
                "django_app must have the same one",
                secret_id,
            )
            raise UpstreamUnavailableError("The secret's sealed value cannot be opened") from error

    def _stored_token(self, binding: Binding) -> str:
        """The desk's bot token in the clear; never logged.

        Raises:
            TelegramTokenRejectedError: No configured key decrypts it: unusable as a revoked
                one, and mended the same way, by connecting again with the bot's token.
        """
        try:
            return self._cipher.decrypt(binding.telegram_token_encrypted)
        except UndecryptableError as error:
            logger.warning(
                "Desk {} has a Telegram token no configured CHAT_ENCRYPTION_KEY decrypts; "
                "connect the bot again with its token",
                binding.id,
            )
            raise TelegramTokenRejectedError() from error

    async def _reconnect_secret(self, binding: Binding) -> str:
        """The secret a reconnect registers: the desk's pending one, when it has one that
        decrypts, else a new one, recorded as pending (`_record_pending_secret`).

        A pending secret is left by an earlier reconnect that was not stored; Telegram may hold
        it. Sending it again keeps that true whatever this reconnect's `setWebhook` answers: a
        new secret, should Telegram refuse it or its answer be lost, would replace the one the
        desk still admits by one Telegram may never hold, and the bot's updates would be refused.
        """
        if binding.telegram_pending_secret_encrypted is not None:
            try:
                return self._cipher.decrypt(binding.telegram_pending_secret_encrypted)
            except UndecryptableError:
                logger.warning(
                    "Desk {} has a pending Telegram webhook secret no configured "
                    "CHAT_ENCRYPTION_KEY decrypts; the reconnect registers a new one",
                    binding.id,
                )
        secret = new_webhook_secret()
        await self._record_pending_secret(binding.id, secret)
        return secret

    async def _record_pending_secret(self, binding_id: UUID, secret: str) -> None:
        """Store the secret about to be registered as the desk's pending one, its hash and its
        ciphertext, and commit it in a transaction of its own, so a failed `setWebhook` keeps it.

        Uses a second connection because the caller's transaction holds the desk's and the
        bot's advisory locks until it commits; that transaction holds no row lock on the desk,
        so this one does not wait on it. Left in place when `setWebhook` fails, also when
        Telegram surely did not take the webhook: the next reconnect sends this same secret
        again rather than a new one, so a webhook Telegram took without its answer reaching
        the desk stays admitted however many reconnects fail after it.
        """
        async with self._uow() as uow:
            await uow.bindings.set_telegram_pending_secret(
                binding_id, secret_hash(secret), self._cipher.encrypt(secret)
            )
            await uow.commit()

    async def _store_connection(
        self,
        uow: AbstractUnitOfWork,
        binding_id: UUID,
        org_id: int,
        bot_token: str,
        secret: str,
        bot_id: int,
        bot_username: str,
    ) -> Binding:
        """Store the connection under the desk's row lock, checking again what may have changed
        since the first read, and commit; the push status and hold of any connection it
        replaces go with it, and with another bot's connection also its pending pushes.

        The bot's lock, held since before the first check, keeps every other connect of the bot
        out until the commit: the unique index on the bot id is then never what refuses it.
        """
        binding = await uow.bindings.get(binding_id, org_id=org_id, for_update=True)
        if binding is None:
            raise NotFoundError()
        if binding.bot_api_enabled:
            raise BotApiEnabledError()
        await self._ensure_bot_free(uow, bot_id, binding)
        if binding.telegram_connected and binding.telegram_bot_id != bot_id:
            # The old bot's replies cannot go out through the new one: its chats are not the
            # new bot's. Dropped with the desk's hold.
            await uow.deliveries.delete_for_binding(binding.id)
        else:
            await uow.deliveries.clear_desk_backoff(binding.id)
        binding.connect_telegram(
            token_encrypted=self._cipher.encrypt(bot_token),
            secret_hash=secret_hash(secret),
            bot_id=bot_id,
            bot_username=bot_username,
            now=utcnow(),
        )
        binding.updated_at = utcnow()
        await uow.bindings.update(binding)
        await uow.commit()
        return binding

    async def disconnect(self, binding_id: UUID, org_id: int, user_id: int) -> None:
        """Disconnect the desk from its Telegram bot; a desk without one changes nothing.

        The bot's webhook is removed when it is still the desk's (best effort: a Telegram
        failure is logged and does not stop the disconnect). The token, the secrets and the bot
        are erased, the desk's pending pushes dropped and its push status cleared, in
        one transaction. Recorded as `updated`, unless nothing was connected.

        Raises:
            NotFoundError: No such desk in `org_id`.
            TelegramChangeInProgressError: Another Telegram change of the desk, or its delete,
                is running; nothing is changed.
        """
        async with self._uow() as uow:
            binding = await self.lock_desk(uow, binding_id, org_id)
            if not binding.telegram_connected:
                return
            await self.release_webhook(binding.telegram_token_encrypted, binding.id)
            binding = await uow.bindings.get(binding_id, org_id=org_id, for_update=True)
            if binding is None:
                raise NotFoundError()
            binding.disconnect_telegram()
            await uow.deliveries.delete_for_binding(binding.id)
            binding.updated_at = utcnow()
            await uow.bindings.update(binding)
            await uow.commit()
        await self._record(org_id, user_id, binding)

    @staticmethod
    async def lock_desk(uow: AbstractUnitOfWork, binding_id: UUID, org_id: int) -> Binding:
        """Take the desk's Telegram lock in `uow`'s transaction, without waiting, and read the
        desk under it.

        The desk is read whether or not the lock was taken, so a desk of another org answers
        404, never 409: a refusal says nothing about another org's desks.

        Raises:
            NotFoundError: No such desk in `org_id`.
            TelegramChangeInProgressError: Another transaction holds the desk's Telegram lock.
        """
        locked = await uow.bindings.try_lock_telegram_desk(binding_id)
        binding = await uow.bindings.get(binding_id, org_id=org_id)
        if binding is None:
            raise NotFoundError()
        if not locked:
            raise TelegramChangeInProgressError()
        return binding

    @staticmethod
    async def lock_bot(uow: AbstractUnitOfWork, bot_id: int) -> None:
        """Take the Telegram bot's lock in `uow`'s transaction, without waiting; after the
        desk's (`lock_desk`).

        Raises:
            TelegramChangeInProgressError: Another transaction holds the bot's lock.
        """
        if not await uow.bindings.try_lock_telegram_bot(bot_id):
            raise TelegramChangeInProgressError()

    async def release_webhook(self, token_encrypted: str, binding_id: UUID) -> None:
        """Remove the bot's webhook when it still points at this desk; best effort.

        A webhook someone else set since is left alone. A failure (Telegram unreachable, a token
        it no longer takes, one no configured key decrypts) is logged, never the token, and
        not raised: the desk's own change goes on without it.
        """
        try:
            token = self._cipher.decrypt(token_encrypted)
        except UndecryptableError:
            logger.warning(
                "Desk {} has a Telegram token no configured CHAT_ENCRYPTION_KEY decrypts; its "
                "webhook is left with Telegram",
                binding_id,
            )
            return
        await self._remove_webhook(token, binding_id)

    async def _remove_webhook(self, token: str, binding_id: UUID) -> None:
        """`release_webhook` for a token in the clear."""
        try:
            if not (await self._current_webhook(token, binding_id)).points_here:
                return
            self._expect_ok(await self._api.call(token, "deleteWebhook"))
        except (TelegramTokenRejectedError, TelegramUnavailableError) as error:
            logger.warning(
                "Could not remove the Telegram webhook of desk {}: {}", binding_id, error.code
            )

    async def _bot(self, token: str) -> tuple[int, str]:
        """The bot's id and username, from `getMe`."""
        bot = self._expect_ok(await self._api.call(token, "getMe"))
        if (
            not isinstance(bot, dict)
            or not isinstance(bot.get("id"), int)
            or not isinstance(bot.get("username"), str)
        ):
            raise TelegramUnavailableError("getMe answered without the bot's id and username")
        return bot["id"], bot["username"]

    async def _current_webhook(self, token: str, binding_id: UUID) -> TelegramWebhookInfo:
        """Where the bot sends its updates now (`url` empty when nowhere), by
        `getWebhookInfo`, and whether that is the desk's webhook.

        Raises:
            TelegramTokenRejectedError: Telegram answered 401 or 404.
            TelegramUnavailableError: Telegram gave no usable answer, or one without a url.
        """
        answer = self._expect_ok(await self._api.call(token, "getWebhookInfo"))
        info = parse_webhook_info(answer, self.webhook_url(binding_id))
        if info is None:
            raise TelegramUnavailableError("getWebhookInfo answered without a url")
        return info

    @staticmethod
    def _expect_ok(result: TelegramApiResult):
        """The call's `result`.

        Raises:
            TelegramTokenRejectedError: Telegram answered 401 or 404.
            TelegramUnavailableError: Any other answer but a 2xx with `ok: true`, or none.
        """
        if result.ok:
            return result.result
        if result.status in TOKEN_REJECTED_STATUSES:
            raise TelegramTokenRejectedError()
        # The status or the failure's kind only: Telegram's description is not logged.
        reason = f"HTTP {result.status}" if result.status else result.failure.value
        raise TelegramUnavailableError(reason)

    @staticmethod
    async def _ensure_bot_free(uow: AbstractUnitOfWork, bot_id: int, binding: Binding) -> None:
        """Refuse a bot another desk has; its name is shown only within the caller's org."""
        holder = await uow.bindings.get_by_telegram_bot_id(bot_id)
        if holder is not None and holder.id != binding.id:
            raise TelegramBotInUseError(holder.name if holder.org_id == binding.org_id else None)

    async def _record(self, org_id: int, user_id: int, binding: Binding) -> None:
        """Record the committed change as `updated`; best effort, as every desk change."""
        desk_action = DeskAction(
            action=UserAction.UPDATED,
            org_id=org_id,
            actor_user_id=user_id,
            desk_id=binding.id,
            desk_name=binding.name,
        )
        try:
            await self._user_actions.record_desk_action(desk_action)
        except UpstreamUnavailableError as error:
            logger.warning("Could not record the Telegram change of desk {}: {}", binding.id, error)
