import abc
from collections.abc import Awaitable, Callable


class AbstractTunnelProvider(abc.ABC):
    """
    Defines the "contract" for any tunnel provider (Ngrok, Cloudflare, SSH, etc.).
    """

    def __init__(self, auth_token: str | None = None, domain: str | None = None):
        """
        Keep the optional credentials and public domain. Where a provider forwards to (a host
        and port) is its own business: a provider that opens no tunnel has no target.
        """
        self._auth_token = auth_token
        self._domain = domain
        self._public_url: str | None = None
        self._on_url_set: Callable[[str], Awaitable[None]] | None = None

        # New common state flag
        self._is_running: bool = False

    @abc.abstractmethod
    async def connect(self):
        """
        Entry point to start the tunnel service.
        Implementation should set self._is_running to True.

        Returns only once the provider can receive requests, with its URL published if it
        has one of its own; otherwise raises, and the caller must still disconnect() the
        tunnel to release what the attempt left.
        """
        raise NotImplementedError

    @abc.abstractmethod
    async def disconnect(self):
        """
        Shutdown the tunnel service.
        Implementation should set self._is_running to False.
        """
        raise NotImplementedError

    @property
    def public_url(self) -> str | None:
        """
        Return the current public URL of the tunnel.
        """
        return self._public_url

    @property
    def is_active(self) -> bool:
        """
        Check if the tunnel provider is supposed to be running.
        Note: This reflects the intended state, not necessarily the network health.
        """
        return self._is_running
