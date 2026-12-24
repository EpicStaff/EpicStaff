import asyncio
from collections.abc import Callable
from datetime import datetime

from domain.models import Binding
from loguru import logger

from application.orchestrators.telegram import TelegramConnector
from application.ports import AbstractUnitOfWork

# Conversations deleted per transaction, with everything they own.
PURGE_BATCH = 500
# Desks whose Telegram webhook an org purge removes at once. The rest wait: the calls share the
# httpx pool of the push deliveries, which a large org would otherwise take whole.
WEBHOOK_RELEASE_CONCURRENCY = 10
# Upper bound on removing an org's webhooks, well under the 30 s Django waits for the purge.
WEBHOOK_RELEASE_TIMEOUT_SECONDS = 15


class RetentionOrchestrator:
    """Deletes the conversations an organization's retention policy has expired, and all the
    data of an organization EpicStaff has deleted."""

    def __init__(
        self,
        uow_factory: Callable[[], AbstractUnitOfWork],
        *,
        telegram: TelegramConnector,
        batch_size: int = PURGE_BATCH,
    ):
        self._uow = uow_factory
        self._telegram = telegram
        self._batch_size = batch_size

    async def purge_conversations(self, org_id: int, older_than: datetime) -> int:
        """Delete the org's conversations silent since before `older_than`, with what they own.

        Open conversations go too: an Ongoing desk never closes one, so a thread is deleted
        once it has been silent past retention, and a thread still in use keeps its whole
        history. One transaction per batch, committed before the next starts: a purge
        interrupted part way keeps what it already deleted, and the next one takes the rest.
        Conversations with a run in progress, those whose run's callback is still owed, and
        rows another transaction holds right now are left alone.

        Returns:
            How many conversations were deleted.
        """
        total = 0
        try:
            while True:
                async with self._uow() as uow:
                    deleted = await uow.conversations.delete_inactive_batch(
                        org_id, older_than, self._batch_size
                    )
                    await uow.commit()
                total += deleted
                if deleted < self._batch_size:
                    break
        finally:
            # Logged even when a later batch fails: the batches before it are already gone.
            logger.info(
                "Retention purge deleted {} conversations of org {} inactive before {}",
                total,
                org_id,
                older_than.isoformat(),
            )
        return total

    async def count_organization_conversations(self, org_id: int) -> int:
        """How many conversations `purge_organization` would delete for the org right now."""
        async with self._uow() as uow:
            return await uow.conversations.count_in_org(org_id)

    async def purge_organization(self, org_id: int) -> int:
        """Delete everything the chat holds for an org EpicStaff has deleted.

        The caller decides that the org is gone; the chat cannot tell. Conversations go first,
        whatever their state, in committed batches like `purge_conversations`, so a purge
        interrupted part way keeps what it deleted; nothing retries it, but calling it again
        for the same org deletes the rest. Then the webhook of each desk connected to Telegram
        is removed when it still points at the desk (best effort, never failing the purge; see
        `TelegramConnector.release_webhook`), outside any transaction. Then one
        transaction deletes the org's desks, with their operator aliases, daily usage, visitor
        number counters and any conversation started since, and its operators' display names.
        Calling it again, or for an org with no data, deletes nothing and returns 0.

        Returns:
            How many conversations the batches deleted; one a visitor started during the purge
            goes with its desk and is not counted.
        """
        conversations = desks = operator_names = 0
        try:
            while True:
                async with self._uow() as uow:
                    deleted = await uow.conversations.delete_org_batch(org_id, self._batch_size)
                    await uow.commit()
                conversations += deleted
                if deleted < self._batch_size:
                    break
            await self._release_telegram_webhooks(org_id)
            async with self._uow() as uow:
                desks = await uow.bindings.delete_all_in_org(org_id)
                operator_names = await uow.operator_profiles.delete_all_in_org(org_id)
                await uow.commit()
        finally:
            # Logged even when a later step fails: the batches before it are already gone.
            logger.info(
                "Organization purge deleted {} conversations, {} desks and {} operator names of "
                "org {}",
                conversations,
                desks,
                operator_names,
                org_id,
            )
        return conversations

    async def _release_telegram_webhooks(self, org_id: int) -> None:
        """Remove the webhooks of the org's Telegram desks, so Telegram stops posting to a desk
        about to be gone and a later connect of the bot elsewhere sees no conflict.

        Best effort, never raising: an unexpected error of one desk is logged by its type and
        the others go on; whatever is not done after `WEBHOOK_RELEASE_TIMEOUT_SECONDS` is
        cancelled, which leaves that bot's webhook in place and changes nothing else. Read
        without a lock and called outside any transaction: a slow Telegram holds no connection
        or row. At most `WEBHOOK_RELEASE_CONCURRENCY` desks are released at a time. A desk
        connected between this read and the delete keeps its webhook.
        """
        async with self._uow() as uow:
            desks = [desk for desk in await uow.bindings.list(org_id) if desk.telegram_connected]
        limit = asyncio.Semaphore(WEBHOOK_RELEASE_CONCURRENCY)

        async def release(desk: Binding) -> None:
            async with limit:
                await self._telegram.release_webhook(desk.telegram_token_encrypted, desk.id)

        try:
            async with asyncio.timeout(WEBHOOK_RELEASE_TIMEOUT_SECONDS):
                results = await asyncio.gather(
                    *(release(desk) for desk in desks), return_exceptions=True
                )
        except TimeoutError:
            logger.warning(
                "Removing the Telegram webhooks of org {} took over {} s; the rest are left "
                "with Telegram",
                org_id,
                WEBHOOK_RELEASE_TIMEOUT_SECONDS,
            )
            return
        for desk, result in zip(desks, results, strict=True):
            if isinstance(result, BaseException):
                # The type only: an error's text may carry the bot token or a Telegram URL.
                logger.warning(
                    "Could not remove the Telegram webhook of desk {}: {}",
                    desk.id,
                    type(result).__name__,
                )
