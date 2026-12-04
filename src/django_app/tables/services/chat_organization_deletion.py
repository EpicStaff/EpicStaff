"""The chat service's part in deleting an organization.

The chat keeps an organization's desks, conversations, messages and operators' names in its
own database, keyed by the organization's id, so the Collector cascade never reaches them. Once
the delete commits, the chat is asked to purge them, like the organization's storage files: a
failure is logged and never undoes the delete. Nothing happens while the chat is disabled.
"""

from collections.abc import Callable

import httpx
from django.conf import settings
from foundation.transport.http import ClientError
from loguru import logger
from rbac.governance.organization_deletion import OrganizationDeletionCounts, PostCommitCleanup
from rbac.models import Organization
from tables.clients.chat import ChatInternalClient

CHAT_CONVERSATIONS = "chat_conversations"
# The count runs before the delete takes its locks, but inside its transaction: a chat that
# hangs must not hold the database connection for long.
COUNT_TIMEOUT = httpx.Timeout(5.0, connect=2.0)


class ChatOrganizationDeletion:
    """Purges a deleted organization's data from the chat service once the delete commits."""

    def __init__(self, chat_client: Callable[..., ChatInternalClient] = ChatInternalClient):
        self._chat_client = chat_client

    def resource_names(self) -> dict[str, str]:
        return {}

    def excluded_resource_labels(self) -> frozenset[str]:
        return frozenset()

    def count_external_artifacts(self, organization: Organization) -> dict[str, int]:
        """`chat_conversations`: what the chat's purge would delete. Never raises: a chat that
        cannot answer is logged and counts nothing."""
        if not settings.CHAT_ENABLED:
            return {}
        try:
            with self._chat_client(timeout=COUNT_TIMEOUT) as chat:
                conversations = chat.count_conversations(organization.pk)
        except Exception:  # the delete report must not fail over a count
            logger.exception(
                "Could not count the chat conversations of organization {}", organization.pk
            )
            return {}
        return {CHAT_CONVERSATIONS: conversations}

    def count(self, organization: Organization) -> OrganizationDeletionCounts:
        # No EpicStaff row is the chat's; its conversations are counted as external artifacts.
        return OrganizationDeletionCounts()

    def sweep(self, organization: Organization) -> PostCommitCleanup | None:
        """Delete no row; return the chat purge to run once the delete commits."""
        if not settings.CHAT_ENABLED:
            return None
        # Captured now: the Collector delete that follows clears organization.pk.
        organization_id = organization.pk

        def purge_chat_data() -> None:
            self._purge(organization_id)

        return purge_chat_data

    def _purge(self, organization_id: int) -> None:
        try:
            with self._chat_client() as chat:
                deleted = chat.purge_organization(organization_id)
        # ValueError and KeyError: a 2xx answer whose body is not the expected JSON. Caught
        # here so every failure is logged through loguru, not by Django's on_commit fallback.
        except (ClientError, ValueError, KeyError) as error:
            logger.error(
                "Could not purge the chat data of deleted organization {}: {!r}. Nothing "
                "retries it; call DELETE /chat/internal/v1/organizations/{} to delete the rest",
                organization_id,
                error,
                organization_id,
            )
            return
        logger.info(
            "Purged the chat data of deleted organization {}: {} conversations",
            organization_id,
            deleted,
        )
