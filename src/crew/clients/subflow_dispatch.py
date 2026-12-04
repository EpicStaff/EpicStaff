import asyncio
from dataclasses import dataclass

import httpx
from loguru import logger

# Same connection handling as KeyValueClient: Django's app server closes a keep-alive
# connection after 2 s idle, ours must expire first.
KEEPALIVE_EXPIRY_SECONDS = 1.0
# Wait before each retry of a call whose connection failed; a call gets one attempt more than
# there are waits.
RETRY_BACKOFF_SECONDS = (0.2, 0.4, 0.8)
# Dispatch is not idempotent: every accepted call creates a child session. Only a ConnectError
# proves the request never reached Django, so only it is retried. After any other transport
# error (a read or write failure, a dropped connection, a timeout) Django may already have
# committed the child, and a second call would start a duplicate.
_RETRYABLE_ERRORS = (httpx.ConnectError,)
# Errors that prove the request was never sent: no connection could be made or obtained.
_NEVER_SENT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)

COULD_NOT_START_MESSAGE = "subflow could not be started"
MAY_HAVE_STARTED_MESSAGE = "subflow start was interrupted; it may still have started"
SERVER_BUSY_MESSAGE = "server is busy; subflow not started"

_BODY_KEYS = frozenset({"started", "session_id", "error"})


@dataclass(frozen=True)
class DispatchOutcome:
    started: bool
    session_id: int | None
    error: str | None


_COULD_NOT_START = DispatchOutcome(False, None, COULD_NOT_START_MESSAGE)
_SERVER_BUSY = DispatchOutcome(False, None, SERVER_BUSY_MESSAGE)


class SubflowDispatchClient:
    """Async client for Django's internal route that starts a fire-and-forget subflow session."""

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
            # only dispatch calls fail (see dispatch).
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
            logger.info("SubflowDispatchClient started, base_url={}", self._base_url)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
            logger.info("SubflowDispatchClient closed")

    async def dispatch(self, session_id: int, node_id: int, input: dict) -> DispatchOutcome:
        """Ask Django to start the node's subflow as a separate session. Never raises.

        `session_id` is the root session: Django checks it is still active and counts the
        dispatch against its dispatch tree. The outcome comes from the response body, whatever the status.
        """
        if self._client is None:
            logger.error("SubflowDispatchClient.start() was not called; dispatch refused")
            return _COULD_NOT_START
        if not self._api_key:
            logger.error("DJANGO_API_KEY is not configured; subflow dispatch can't reach Django")
            return _COULD_NOT_START
        url = f"internal/sessions/{session_id}/subflow-dispatch/"
        try:
            # Serialized here, before anything is sent: the input is flow state and can hold
            # values JSON cannot carry (datetime, set, bytes, NaN).
            request = self._client.build_request(
                "POST", url, json={"node_id": node_id, "input": input}
            )
        except (TypeError, ValueError) as e:
            # Only the exception type is logged: its message can quote the input.
            logger.warning(
                "Subflow dispatch for node {} of session {} has an input that is not JSON: {}",
                node_id,
                session_id,
                type(e).__name__,
            )
            return _COULD_NOT_START
        try:
            response = await self._send(request)
        except httpx.RequestError as e:
            sent = not isinstance(e, _NEVER_SENT_ERRORS)
            logger.warning(
                "Subflow dispatch for node {} of session {} failed with {}",
                node_id,
                session_id,
                type(e).__name__,
            )
            if sent:
                return DispatchOutcome(False, None, MAY_HAVE_STARTED_MESSAGE)
            return _COULD_NOT_START
        return self._outcome_from(response, session_id, node_id)

    async def _send(self, request: httpx.Request) -> httpx.Response:
        """Send, retrying _RETRYABLE_ERRORS after each RETRY_BACKOFF_SECONDS wait.

        The last attempt's error, and any other error, propagate unchanged.
        """
        assert self._client is not None
        url = request.url.path
        for attempt, wait in enumerate(RETRY_BACKOFF_SECONDS, start=1):
            try:
                return await self._client.send(request)
            except _RETRYABLE_ERRORS as e:
                # The path names the session; it carries no secrets.
                logger.warning(
                    "Subflow dispatch call {} attempt {} failed with {}; retrying in {}s",
                    url,
                    attempt,
                    type(e).__name__,
                    wait,
                )
                await asyncio.sleep(wait)
        return await self._client.send(request)

    @staticmethod
    def _outcome_from(response: httpx.Response, session_id: int, node_id: int) -> DispatchOutcome:
        """Read Django's `{"started", "session_id", "error"}` body; anything else is a failure.

        An auth failure or a server error carries DRF's `{"detail": ...}` or HTML, not this body.
        A 503 without it is Django's request admission refusing the call before the view
        ran, so no child was started.
        """
        try:
            body = response.json()
        except ValueError:
            body = None
        if (
            isinstance(body, dict)
            and body.keys() == _BODY_KEYS
            and isinstance(body["started"], bool)
            and (
                body["session_id"] is None
                or (
                    isinstance(body["session_id"], int) and not isinstance(body["session_id"], bool)
                )
            )
            and (body["error"] is None or isinstance(body["error"], str))
        ):
            return DispatchOutcome(body["started"], body["session_id"], body["error"])
        if response.status_code == httpx.codes.SERVICE_UNAVAILABLE:
            logger.warning(
                "Subflow dispatch for node {} of session {} was refused: Django is busy",
                node_id,
                session_id,
            )
            return _SERVER_BUSY
        logger.warning(
            "Subflow dispatch for node {} of session {} got status {} without the expected body",
            node_id,
            session_id,
            response.status_code,
        )
        return _COULD_NOT_START
