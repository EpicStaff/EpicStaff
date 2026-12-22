import hmac
from collections.abc import Callable
from uuid import UUID

from domain.allowed_senders import is_allowed_sender
from domain.errors import InvalidBotKeyError, SenderNotAllowedError, UndecryptableError
from loguru import logger

from application.orchestrators.conversation import gate_desk
from application.ports import AbstractCipher, AbstractUnitOfWork


class BotGate:
    """Lets a desk's own bot into the bot API, before its request body is read."""

    def __init__(self, uow_factory: Callable[[], AbstractUnitOfWork], *, cipher: AbstractCipher):
        self._uow = uow_factory
        self._cipher = cipher

    async def admit(self, binding_id: UUID, bot_key: str | None, caller_address: str) -> None:
        """Check, in this order, the bot key, the caller's address and the desk's state.

        The key comes first, so a caller without it learns nothing else about the desk. The
        check stands for the request: a key rotated or a desk paused while the request is past
        it is as if it changed a moment later.

        Raises:
            InvalidBotKeyError: No key, a wrong one, another desk's, an unknown desk or a desk
                without a key; all alike. A stored key no configured encryption key decrypts is
                refused the same way, and logged.
            SenderNotAllowedError: The desk lists its allowed senders and `caller_address` is
                not among them.
            BindingInactiveError: The desk is paused.
            BindingBrokenError: The desk's flow is gone.
        """
        async with self._uow() as uow:
            binding = await uow.bindings.get(binding_id)
        if binding is None or binding.bot_key_encrypted is None or not bot_key:
            raise InvalidBotKeyError()
        try:
            expected = self._cipher.decrypt(binding.bot_key_encrypted)
        except UndecryptableError as error:
            logger.error(
                "Desk {} has a bot key no configured CHAT_ENCRYPTION_KEY decrypts; its bot is "
                "refused until the key is created again",
                binding.id,
            )
            raise InvalidBotKeyError() from error
        # As bytes: compare_digest raises TypeError on a non-ASCII str instead of answering False.
        if not hmac.compare_digest(bot_key.encode(), expected.encode()):
            raise InvalidBotKeyError()
        if not is_allowed_sender(
            binding.bot_source_mode, binding.bot_allowed_source_cidrs, caller_address
        ):
            raise SenderNotAllowedError()
        gate_desk(binding)
