import asyncio
import contextlib
import json
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, AsyncIterable, Callable
from dataclasses import dataclass
from functools import partial

from asgiref.sync import sync_to_async
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection
from django.http import JsonResponse, StreamingHttpResponse
from django.views import View
from monitoring.metrics import OPEN_STREAMS
from rbac.exceptions import InvalidSseTicketError
from rbac.identity.tickets import reload_active_user, sse_ticket_service
from rest_framework.exceptions import APIException
from tables.services.redis_service import RedisService
from tables.services.session_access import ACCESS_RECHECK_INTERVAL_SECONDS
from tables.utils.memory_trim import read_rss_mb, start_periodic_malloc_trim
from utils.exception_handler import api_exception_response
from utils.logger import logger

redis_service = RedisService()


_active_sse_count: int = 0


def _log_sse_state(action: str, view_name: str) -> None:
    rss_mb = read_rss_mb()
    pool = redis_service.async_redis_client.connection_pool
    redis_used = len(getattr(pool, "_in_use_connections", []) or [])
    redis_avail = len(getattr(pool, "_available_connections", []) or [])
    logger.info(
        f"SSE {action} | view={view_name} active={_active_sse_count} "
        f"rss={rss_mb:.1f}MB redis_used={redis_used} redis_avail={redis_avail}"
    )


@dataclass(frozen=True)
class SerializedEvent:
    """An event whose data is already JSON, sent as it is instead of encoded again."""

    event: str
    data: str


def _close_database_connection() -> None:
    # Looked up here, in the thread the stream's queries run in: Django keeps one
    # connection per thread, so `sync_to_async(connection.close)` would bind the event
    # loop thread's connection and fail when called from this one.
    connection.close()


class _StreamAccessRevokedError(Exception):
    """The stream's user failed the access re-check; the stream ends without another frame."""


class SSEMixin(View, ABC):
    """
    A reusable mixin to stream server-sent events (SSE).
    Override `authorize()`, `get_initial_data()` and `get_live_updates()` in your
    view, and `get_channels()` when the live updates come from Redis pub/sub.

    Access is checked when the stream opens (`authorize()`) and again before the first
    frame (pings included) once `access_recheck_interval` seconds have passed since the
    last successful check (`recheck_access()`), so a stream whose user lost access ends
    within about that long.

    The mixin may close the stream's database connection between any two awaits of
    `get_initial_data()` / `get_live_updates()`, so a view must not hold a server-side
    cursor or an open transaction across an await.
    """

    ping_interval = 15  # seconds
    access_recheck_interval: float = ACCESS_RECHECK_INTERVAL_SECONDS
    # Set from the ticket in `get()`; None for a session ticket.
    api_key_org_id: int | None = None

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.held_live_messages: list = []
        # The view is created for the request whose `get()` runs the opening check.
        self._access_checked_at = time.monotonic()

    def get_channels(self) -> list[str]:
        """Return the Redis channels whose messages `get_live_updates()` receives.

        The stream subscribes to them before `get_initial_data()` runs, so nothing
        published in between is lost. Default: none, and `get_live_updates()`
        gets ``pubsub=None``.
        """
        return []

    def hold_live_message(self, message: dict) -> None:
        """Keep a message published on `get_channels()` while the initial data was sent.

        `get_live_updates()` must send everything in ``self.held_live_messages``, in
        order, before what it reads from the pubsub. Default: keep the message as is;
        override to keep less of it.
        """
        self.held_live_messages.append(message)

    @abstractmethod
    async def get_initial_data(self):
        """
        Overwrite this function with generator yielding initial data
        Each item should be either:
            - a dict with optional 'event' and required 'data' keys
            - or any JSON-serializable primitive (str, int, etc)
        """

    @abstractmethod
    async def get_live_updates(self, pubsub):
        """
        Overwrite this function with generator yielding updates in while True loop
        `pubsub` is subscribed to `get_channels()`, or None when that is empty.
        Each item should be either:
            - a dict with optional 'event' and required 'data' keys
            - or any JSON-serializable primitive (str, int, etc)
        """

    async def _data_generator(
        self,
        callback: Callable[[], AsyncIterable[dict | str | int | float | bool | None]],
    ) -> AsyncGenerator[str, None]:
        """
        SSE data generator.

        Args:
            callback: A callable returning an async iterable of items.
                Each item should be either:
                    - a dict with optional 'event' and required 'data' keys
                    - or any JSON-serializable primitive (str, int, etc)

        Yields:
            str: Server-Sent Events (SSE) formatted strings.
        """

        items = callback().__aiter__()
        next_item = None
        last_sent = time.monotonic()
        access_revoked = False
        try:
            while True:
                if next_item is None:
                    next_item = asyncio.ensure_future(items.__anext__())

                # The live-update generator blocks inside one __anext__ until Redis
                # delivers something, so the ping and the access re-check are timed from
                # outside it. asyncio.wait leaves the pending __anext__ running when the
                # timeout expires; wait_for would cancel it and break the generator.
                # Waking for the re-check too ends an idle stream whose user lost access
                # without waiting for its next ping.
                next_deadline = min(
                    last_sent + self.ping_interval,
                    self._access_checked_at + self.access_recheck_interval,
                )
                done, _ = await asyncio.wait(
                    {next_item}, timeout=max(0.0, next_deadline - time.monotonic())
                )
                await self._recheck_access_if_due()
                if not done:
                    if time.monotonic() - last_sent >= self.ping_interval:
                        last_sent = time.monotonic()
                        yield ": ping\n\n"
                    continue

                try:
                    item = next_item.result()
                except StopAsyncIteration:
                    return
                finally:
                    next_item = None

                logger.debug("_data_generator item: {}", item)
                last_sent = time.monotonic()
                if isinstance(item, SerializedEvent):
                    yield f"event: {item.event}\n"
                    # A line break would end the data field early; each line gets its own.
                    yield "".join(f"data: {line}\n" for line in item.data.split("\n")) + "\n"
                elif isinstance(item, dict):
                    if "event" in item:
                        yield f"event: {item['event']}\n"

                    yield f"data: {json.dumps(item.get('data', ''), cls=DjangoJSONEncoder)}\n\n"

                else:
                    yield f"data: {json.dumps(item, cls=DjangoJSONEncoder)}\n\n"
        except _StreamAccessRevokedError:
            access_revoked = True
            raise
        finally:
            # An async generator cannot be closed while its __anext__ is still running.
            if next_item is not None:
                next_item.cancel()
                try:
                    await next_item
                except (asyncio.CancelledError, StopAsyncIteration):
                    pass
                except Exception:
                    # A read that failed while the re-check refused must not replace the
                    # refusal: `event_stream` would send the refused user a fatal-error frame.
                    if not access_revoked:
                        raise
                    logger.exception("SSE read failed while the stream was refused")
            await items.aclose()

    async def event_stream(self, test_mode=False):
        start_periodic_malloc_trim()
        global _active_sse_count
        _active_sse_count += 1
        OPEN_STREAMS.labels(kind="sse").inc()
        view_name = self.__class__.__name__
        _log_sse_state("OPEN", view_name)

        pubsub = None
        try:
            channels = self.get_channels()
            if channels and not test_mode:
                pubsub = redis_service.async_redis_client.pubsub()
                await pubsub.subscribe(*channels)

            # aclosing: the inner generator holds a pending read and the pubsub;
            # closing it here, not whenever it is garbage-collected, releases them.
            async with contextlib.aclosing(
                self._data_generator(self.get_initial_data)
            ) as initial_frames:
                async for data in initial_frames:
                    yield data
                    if pubsub is not None:
                        await self._hold_published_messages(pubsub)
            await self.release_database_connection()

            if test_mode:
                for i in range(3):
                    yield f"data: test event #{i + 1}\n\n"
                return

            async with contextlib.aclosing(
                self._data_generator(partial(self.get_live_updates, pubsub))
            ) as live_frames:
                async for data in live_frames:
                    logger.debug("event_stream data: {}", data)
                    yield data

        except (GeneratorExit, KeyboardInterrupt):
            # The client is gone: nothing can be sent any more, and yielding
            # after GeneratorExit raises RuntimeError and skips the cleanup.
            logger.info("SSE stream {} closed by the client", view_name)
            raise
        except _StreamAccessRevokedError:
            # No closing event: the user may no longer learn anything from this stream.
            logger.info("SSE stream {} ended: its user lost access", view_name)
        except Exception as e:
            logger.error(f"Sending fatal-error event due to error: {e}")
            await self.release_database_connection_before_error()
            yield "\n\nevent: fatal-error\ndata: unexpected error\n\n"
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe()
                    await pubsub.aclose()
                except Exception as e:
                    logger.warning(f"Error closing SSE pubsub: {e}")

            _active_sse_count -= 1
            OPEN_STREAMS.labels(kind="sse").dec()
            _log_sse_state("CLOSE", view_name)

    async def release_database_connection(self) -> None:
        """Close this stream's database connection; the next query opens a new one.

        Django closes it only when the request finishes, which for a stream is when
        the client leaves, so every waiting stream would hold one of the few
        connections Postgres allows. Call it before waiting for live updates.
        """
        await sync_to_async(_close_database_connection)()

    async def release_database_connection_before_error(self) -> None:
        """Release the connection before yielding an error frame, whatever state it is in.

        A client that stops reading blocks that yield, and with it a pooled connection the
        failed work may still hold. A close that fails too must not stop the frame.
        """
        with contextlib.suppress(Exception):
            await self.release_database_connection()

    async def _recheck_access_if_due(self) -> None:
        """Repeat the opening access check once `access_recheck_interval` has passed.

        Reloads `self.user`, refusing an inactive or deleted user as the ticket does at
        open, then runs `recheck_access()`. Releases the database connection the check
        used, as the stream waits next.

        Raises:
            _StreamAccessRevokedError: the user may no longer read this stream.
        """
        if time.monotonic() - self._access_checked_at < self.access_recheck_interval:
            return
        user = await sync_to_async(reload_active_user)(self.user.pk)
        refusal = None
        if user is not None:
            self.user = user
            refusal = await self.recheck_access(self.request, *self.args, **self.kwargs)
        await self.release_database_connection()
        if user is None or refusal is not None:
            raise _StreamAccessRevokedError()
        self._access_checked_at = time.monotonic()

    async def _hold_published_messages(self, pubsub) -> None:
        # Read what was published meanwhile rather than leaving it in Redis: past
        # client-output-buffer-limit Redis drops the subscriber, and a long initial
        # replay of large messages would end the stream.
        while (message := await pubsub.get_message(timeout=0)) is not None:
            if message["type"] == "message":
                self.hold_live_message(message)

    @abstractmethod
    async def authorize(self, request, *args, **kwargs):
        """Decide whether `self.user` may open this stream; return a response to refuse it.

        Runs after the SSE ticket resolves to `self.user` and before the stream
        starts. The ticket proves only who the user is, so every view must check
        access to what it streams (org membership and permission on the resource,
        taken from the streamed row's org: EventSource cannot send
        X-Organization-Id). A ticket issued with a USER API key also sets
        `self.api_key_org_id`: the key acts only in that org, so a row of any other
        org must be refused like a missing one. There is deliberately no
        default: a view without its own check cannot be instantiated, rather
        than streaming to every ticket holder.

        Returns:
            An HttpResponse to refuse the stream, or None to open it.
        """
        raise NotImplementedError

    async def recheck_access(self, request, *args, **kwargs):
        """Decide whether `self.user` may keep this open stream; return a response to end it.

        Runs every `access_recheck_interval` seconds while the stream is open, with
        `self.user` reloaded from the database. A refusal ends the stream; the
        response itself is not sent. Default: `authorize()` again. Override it when
        `authorize()` checks more than access, such as whether a run may start: the
        re-check must refuse only a user who lost access to what the stream shows, so
        an override repeats exactly the access part and leaves state the stream is
        using untouched.

        Returns:
            An HttpResponse to end the stream, or None to keep it.
        """
        return await self.authorize(request, *args, **kwargs)

    def refuse(self, exc: APIException) -> JsonResponse:
        """Return the response refusing the stream for `exc`, for `authorize()` to return."""
        return api_exception_response(exc)

    async def get(self, request, *args, **kwargs):
        ticket = request.GET.get("ticket", "")
        holder = await sync_to_async(sse_ticket_service.consume)(ticket)
        if holder is None:
            return api_exception_response(InvalidSseTicketError())
        self.user = holder.user
        self.api_key_org_id = holder.api_key_org_id

        auth_response = await self.authorize(request, *args, **kwargs)
        if auth_response is not None:
            return auth_response

        test_mode = bool(request.GET.get("test", ""))
        logger.debug(f"Started SSE {'with' if test_mode else 'without'} test mode")
        return StreamingHttpResponse(
            self.event_stream(test_mode=test_mode),
            content_type="text/event-stream",
            headers={
                "Connection": "keep-alive",
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Transfer-Encoding": "chunked",
            },
        )
