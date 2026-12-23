import asyncio
import logging
import re

import httpx
from application.ports import AbstractTelegramApi, PushFailure, TelegramApiResult

# A constant: no request input ever reaches the host the bots' tokens are sent to.
TELEGRAM_API_BASE = "https://api.telegram.org"
# httpx logs every request's URL at INFO ("HTTP Request: POST https://api.telegram.org/bot<token>
# /getMe ..."), and a Bot API URL carries the bot's token in its path.
_TOKEN_IN_URL = re.compile(r"(api\.telegram\.org/bot)[^/\s]+")


class _BotTokenRedactor(logging.Filter):
    """Rewrites a log record that names a Bot API URL with the token replaced."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _TOKEN_IN_URL.sub(r"\1<token>", message)
        if redacted != message:
            # Formatted here: the record's arguments still hold the URL.
            record.msg, record.args = redacted, None
        return True


_REDACTOR = _BotTokenRedactor()


class HttpTelegramApi(AbstractTelegramApi):
    """The Bot API over httpx: JSON POSTs to `api.telegram.org/bot<token>/<method>`.

    The token is in the URL path, so neither a URL nor an httpx error ever leaves this class:
    every outcome is a `TelegramApiResult` holding a status and Telegram's fields, or the
    failure's kind; httpx's own request log line gets the token replaced (`_BotTokenRedactor`).
    Proxies from the environment are not used, and redirects are not followed.
    """

    def __init__(
        self, *, timeout_seconds: float, transport: httpx.AsyncBaseTransport | None = None
    ):
        # A logger's filter runs before any handler, its parents' included; adding it again is
        # a no-op, so every app built in one process shares the one filter.
        logging.getLogger("httpx").addFilter(_REDACTOR)
        self._timeout = timeout_seconds
        self._client = httpx.AsyncClient(
            base_url=TELEGRAM_API_BASE,
            transport=transport,
            timeout=timeout_seconds,
            follow_redirects=False,
            trust_env=False,
        )

    async def call(self, token: str, method: str, params: dict | None = None) -> TelegramApiResult:
        try:
            # httpx limits each phase (connect, write, read); this limits the whole call.
            async with asyncio.timeout(self._timeout):
                response = await self._client.post(f"/bot{token}/{method}", json=params or {})
        except (TimeoutError, httpx.TimeoutException):
            return TelegramApiResult(None, failure=PushFailure.TIMEOUT)
        except httpx.RequestError:
            return TelegramApiResult(None, failure=PushFailure.CONNECTION_ERROR)
        return _result(response)

    async def aclose(self) -> None:
        await self._client.aclose()


def _result(response: httpx.Response) -> TelegramApiResult:
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        body = {}
    parameters = body.get("parameters")
    retry_after = parameters.get("retry_after") if isinstance(parameters, dict) else None
    error_code = body.get("error_code")
    ok = response.is_success and body.get("ok") is True
    return TelegramApiResult(
        response.status_code,
        ok=ok,
        result=body.get("result") if ok else None,
        retry_after=retry_after if _is_count(retry_after) else None,
        error_code=error_code if _is_count(error_code) else None,
    )


def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0
