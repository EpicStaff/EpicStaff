import abc
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum


class PushFailure(StrEnum):
    """Why a push got no HTTP answer; stored as the desk's `delivery_last_error`."""

    TIMEOUT = "timeout"
    CONNECTION_ERROR = "connection_error"
    # The host resolved to an address the service may not call; nothing was sent.
    BLOCKED_ADDRESS = "blocked_address"


@dataclass(frozen=True)
class PushResponse:
    """What one push got back: the bot's HTTP status, or why there is none."""

    status_code: int | None
    failure: PushFailure | None = None


class AbstractDeliverySender(abc.ABC):
    """The HTTP side of the pushes to the desks' bots."""

    @abc.abstractmethod
    async def send(self, url: str, body: bytes, headers: Mapping[str, str]) -> PushResponse:
        """POST `body` to `url` once, within the deployment's push time limit.

        Redirects are not followed (a 3xx is the answer), the answer's body is not read, and
        only an address the deployment allows is connected to. Never raises for the network or
        the bot: every such outcome is a `PushResponse`.
        """
