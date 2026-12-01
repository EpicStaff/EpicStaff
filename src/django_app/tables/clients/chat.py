"""HTTP client for the chat service's internal API.

django_app calls the chat directly at CHAT_UPSTREAM_URL, never through nginx, which answers
404 for `/chat/internal/`. Every call carries CHAT_INTERNAL_API_KEY.
"""

import httpx
from django.conf import settings
from foundation.transport.http import Client

INTERNAL_API_KEY_HEADER = "X-Internal-Api-Key"
ORGANIZATIONS_PATH = "/chat/internal/v1/organizations"
# Bounds how long an organization delete waits after it has committed. The chat commits its
# purge in batches, so giving up keeps what it already deleted.
DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=5.0)


class ChatInternalClient(Client):
    """Calls the chat service's internal API."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
        **httpx_options,
    ):
        super().__init__(
            base_url=base_url or settings.CHAT_UPSTREAM_URL,
            headers={INTERNAL_API_KEY_HEADER: api_key or settings.CHAT_INTERNAL_API_KEY},
            timeout=timeout,
            **httpx_options,
        )

    def count_conversations(self, org_id: int) -> int:
        """Return how many conversations `purge_organization` would delete for the organization.

        Raises:
            ClientError: The chat was unreachable, timed out or did not answer 2xx.
        """
        response = self.get(f"{ORGANIZATIONS_PATH}/{org_id}")
        return response.json()["conversations"]

    def purge_organization(self, org_id: int) -> int:
        """Delete everything the chat holds for an organization EpicStaff has deleted.

        The chat does not check that the organization is gone; it deletes. Call it only once
        the organization's delete has committed.

        Returns:
            Conversations the chat deleted.

        Raises:
            ClientError: The chat was unreachable, timed out or did not answer 2xx. It may
                have deleted some conversations already. Nothing retries it automatically;
                calling it again for the same organization deletes the rest.
        """
        response = self.delete(f"{ORGANIZATIONS_PATH}/{org_id}")
        return response.json()["deleted"]
