import abc


class AbstractTunnelProvider(abc.ABC):
    """
    Defines the "contract" for a tunnel provider: what makes one webhook config reachable.
    """

    def __init__(self):
        self._is_running: bool = False

    @abc.abstractmethod
    async def connect(self):
        """
        Entry point to start the tunnel service.
        Implementation should set self._is_running to True.

        Returns only once the provider can receive requests; otherwise raises, and the
        caller must still disconnect() the tunnel to release what the attempt left.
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
    def is_active(self) -> bool:
        """
        Check if the tunnel provider is supposed to be running.
        Note: This reflects the intended state, not necessarily the network health.
        """
        return self._is_running
