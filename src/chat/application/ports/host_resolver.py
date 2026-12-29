import abc


class AbstractHostResolver(abc.ABC):
    """DNS, as the service sees it before it lets a desk's URL be called."""

    @abc.abstractmethod
    async def resolve(self, host: str) -> list[str]:
        """Every address `host` resolves to, as text, without repeats.

        Raises:
            OSError: The host does not resolve (`socket.gaierror` included).
        """
