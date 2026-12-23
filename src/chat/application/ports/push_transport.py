import abc
from dataclasses import dataclass

from domain.models import Binding, Delivery


@dataclass(frozen=True)
class PushOutcome:
    """How one attempt at a push ended, for the deliverer to settle its row and its desk."""

    # Sent, or refused for good: the row goes. Else it is tried again after its backoff.
    done: bool
    # The desk's `delivery_last_error` (`HTTP <status>` or a fixed word); None when the
    # attempt counts as answered, which clears the desk's status and lifts its hold.
    error: str | None
    # Seconds the destination asked to be left alone for; the retry, and the desk's hold,
    # wait at least this long.
    retry_after: int | None = None
    # Parts of the push delivered so far, earlier attempts included: a retry starts after
    # them. A single-part transport leaves it 0.
    parts_sent: int = 0


class AbstractPushTransport(abc.ABC):
    """The wire of a desk's pushes: one per kind of destination (its own bot, Telegram)."""

    @abc.abstractmethod
    async def push(self, delivery: Delivery, desk: Binding) -> PushOutcome:
        """Send one claimed row to the desk's destination, within the push time limit.

        Never raises for the network or the destination: every such outcome is a `PushOutcome`.

        Raises:
            UndecryptableError: The desk's stored secret does not decrypt; nothing was sent.
        """
