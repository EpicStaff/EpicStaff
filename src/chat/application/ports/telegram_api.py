import abc
from dataclasses import dataclass
from typing import Any

from .delivery_sender import PushFailure


@dataclass(frozen=True)
class TelegramApiResult:
    """What one Bot API call got back: the HTTP status and Telegram's answer, or why there is none.

    Never Telegram's `description`: it is text the chat does not control, so it is neither
    logged nor shown.
    """

    # None when no answer came; `failure` then says why.
    status: int | None
    # True only for a 2xx whose body says `ok: true`.
    ok: bool = False
    # The answer's `result` when `ok`.
    result: Any = None
    # Telegram's `parameters.retry_after` on a 429: seconds before the bot may call again.
    retry_after: int | None = None
    error_code: int | None = None
    failure: PushFailure | None = None


class AbstractTelegramApi(abc.ABC):
    """Telegram's Bot API, the only code that talks to Telegram."""

    @abc.abstractmethod
    async def call(self, token: str, method: str, params: dict | None = None) -> TelegramApiResult:
        """Call the Bot API's `method` as the bot of `token`, once, within the deployment's limit.

        The token must be one `domain.telegram.is_bot_token` accepts: it goes into the URL
        path. Never raises for the network or Telegram, and no outcome carries the token: a
        timeout or a connection error is a result with `failure` set; a redirect is not
        followed (its 3xx is the result).
        """

    @abc.abstractmethod
    async def aclose(self) -> None: ...
