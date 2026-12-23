import asyncio
from enum import StrEnum

import httpx
from loguru import logger
from src.shared.models import PauseRequest

# Same connection handling as SubflowDispatchClient: Django's app server closes a keep-alive
# connection after 2 s idle, ours must expire first.
KEEPALIVE_EXPIRY_SECONDS = 1.0
# Wait before each retry of a call that failed in transport; a call gets one attempt more
# than there are waits.
TRANSPORT_RETRY_BACKOFF_SECONDS = (0.2, 0.4, 0.8)
# Calls that never reached Django, and calls whose answer was lost. Resending the latter is
# safe: Django keys a pause on its `interrupt_id`.
_RETRIED_TRANSPORT_ERRORS = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.ReadError,
    httpx.ReadTimeout,
    httpx.WriteTimeout,
    httpx.RemoteProtocolError,
)
# Django answers 503 with `Retry-After` while it is busy. A wait above the cap is cut to it,
# so a long hint does not hold the crew slot.
BUSY_RETRY_ATTEMPTS = 3
BUSY_RETRY_MAX_WAIT_SECONDS = 5.0


class PauseOutcome(StrEnum):
    STORED = "stored"
    # The session is no longer `run` (stopped meanwhile): crew drops it.
    NOT_RUNNING = "not_running"
    # The checkpoint is over Django's limit: the session can't pause.
    TOO_LARGE = "too_large"
    # Anything else: not configured, unreachable, refused or an unexpected answer.
    FAILED = "failed"


class SessionPauseClient:
    """Async client for Django's internal route that stores a paused session."""

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url
        self._api_key = api_key
        self._timeout = timeout
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    async def start(self) -> None:
        if self._client is None:
            # Same Host override realtime uses, so Django's ALLOWED_HOSTS accepts the call.
            headers = {"Host": "localhost"}
            # DJANGO_API_KEY is optional in local dev: crew must still start without it, and
            # only pauses fail (see pause).
            if self._api_key:
                headers["X-API-Key"] = self._api_key
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                transport=self._transport,
                headers=headers,
                limits=httpx.Limits(
                    max_connections=100,
                    max_keepalive_connections=20,
                    keepalive_expiry=KEEPALIVE_EXPIRY_SECONDS,
                ),
            )
            logger.info("SessionPauseClient started, base_url={}", self._base_url)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
            logger.info("SessionPauseClient closed")

    async def pause(self, session_id: int, pause_request: PauseRequest) -> PauseOutcome:
        """Hand a paused session to Django, which then sets it `wait_for_user`. Never raises.

        Django keys a pause on its `interrupt_id`, so a retried call stores nothing twice.
        """
        if self._client is None:
            logger.error("SessionPauseClient.start() was not called; pause refused")
            return PauseOutcome.FAILED
        if not self._api_key:
            logger.error("DJANGO_API_KEY is not configured; a session can't pause")
            return PauseOutcome.FAILED
        # The body carries the whole checkpoint: encode it off the event loop.
        body = await asyncio.to_thread(pause_request.model_dump_json)
        request = self._client.build_request(
            "POST",
            f"internal/sessions/{session_id}/pause/",
            content=body,
            headers={"Content-Type": "application/json"},
        )
        try:
            response = await self._send(request)
        except httpx.RequestError as error:
            logger.warning("Pause of session {} failed with {}", session_id, type(error).__name__)
            return PauseOutcome.FAILED
        return self._outcome_from(response, session_id)

    async def _send(self, request: httpx.Request) -> httpx.Response:
        """Send, retrying a transport error and a 503; the last attempt's result propagates.

        Each kind has its own bounded count, so a call makes at most
        1 + len(TRANSPORT_RETRY_BACKOFF_SECONDS) + BUSY_RETRY_ATTEMPTS attempts.
        """
        assert self._client is not None
        busy_attempts = 0
        transport_attempts = 0
        while True:
            try:
                response = await self._client.send(request)
            except _RETRIED_TRANSPORT_ERRORS as error:
                if transport_attempts == len(TRANSPORT_RETRY_BACKOFF_SECONDS):
                    raise
                wait = TRANSPORT_RETRY_BACKOFF_SECONDS[transport_attempts]
                transport_attempts += 1
                logger.warning(
                    "Pause call {} failed with {}; retrying in {}s",
                    request.url.path,
                    type(error).__name__,
                    wait,
                )
                await asyncio.sleep(wait)
                continue
            if (
                response.status_code != httpx.codes.SERVICE_UNAVAILABLE
                or busy_attempts == BUSY_RETRY_ATTEMPTS
            ):
                return response
            busy_attempts += 1
            wait = _retry_after_seconds(response)
            logger.warning(
                "Pause call {} refused: Django is busy; retrying in {}s", request.url.path, wait
            )
            await asyncio.sleep(wait)

    @staticmethod
    def _outcome_from(response: httpx.Response, session_id: int) -> PauseOutcome:
        if response.status_code in (httpx.codes.OK, httpx.codes.CREATED):
            return PauseOutcome.STORED
        if response.status_code == httpx.codes.CONFLICT:
            return PauseOutcome.NOT_RUNNING
        # Checked by status alone: a reverse proxy can refuse the body before Django sees it.
        if response.status_code == httpx.codes.REQUEST_ENTITY_TOO_LARGE:
            return PauseOutcome.TOO_LARGE
        logger.warning("Pause of session {} got status {}", session_id, response.status_code)
        return PauseOutcome.FAILED


def _retry_after_seconds(response: httpx.Response) -> float:
    try:
        wait = float(response.headers.get("Retry-After", ""))
    except ValueError:
        wait = TRANSPORT_RETRY_BACKOFF_SECONDS[-1]
    return min(max(wait, 0.0), BUSY_RETRY_MAX_WAIT_SECONDS)
