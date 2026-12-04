from collections.abc import Callable
from datetime import datetime

from loguru import logger

from application.ports import AbstractUnitOfWork

# Conversations deleted per transaction, with everything they own.
PURGE_BATCH = 500


class RetentionOrchestrator:
    """Deletes the conversations an organization's retention policy has expired, and all the
    data of an organization EpicStaff has deleted."""

    def __init__(
        self, uow_factory: Callable[[], AbstractUnitOfWork], *, batch_size: int = PURGE_BATCH
    ):
        self._uow = uow_factory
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
        for the same org deletes the rest. Then one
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
