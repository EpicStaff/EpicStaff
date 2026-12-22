import asyncio
from collections.abc import AsyncIterator, Iterator

from asgiref.sync import sync_to_async

_END = object()


async def async_chunks(chunks: Iterator[bytes]) -> AsyncIterator[bytes]:
    """Serve a blocking byte iterator to an ASGI response one chunk at a time.

    Django serves a `StreamingHttpResponse` holding a sync iterator on ASGI by
    draining it into a list first, so the whole body sits in memory before the first
    byte is sent. An async iterator is streamed as it is produced, so a large
    download passes through in bounded memory.

    Each chunk is read on a worker thread so the blocking storage read does not stall
    the event loop. The source is closed when it is exhausted, fails, or the client
    goes away and the response is cancelled; a source without `close()` is fine.
    When cancelled mid-read, the in-flight chunk read is awaited (at most one chunk)
    before the source is closed, so the close never races the read.
    """
    iterator = iter(chunks)
    pending_read: asyncio.Future | None = None
    try:
        while True:
            # Not thread-sensitive: the sources only read object storage and never
            # touch the database, so they need no request-bound connection.
            pending_read = asyncio.ensure_future(
                sync_to_async(next, thread_sensitive=False)(iterator, _END)
            )
            # Shield: cancelling this consumer must not cancel the read task, which
            # would only abandon the await while the thread keeps running.
            chunk = await asyncio.shield(pending_read)
            pending_read = None
            if chunk is _END:
                return
            yield chunk
    finally:
        # A cancelled await does not stop the worker thread, and closing a generator
        # that is still running raises "generator already executing". So let the
        # read finish first (bounded by one chunk), ignoring its result or error.
        # A second cancellation during this wait propagates after close is attempted.
        try:
            if pending_read is not None and not pending_read.done():
                await asyncio.wait([pending_read])
            if pending_read is not None and not pending_read.cancelled():
                pending_read.exception()  # mark retrieved, avoid "never retrieved" log
        finally:
            close = getattr(iterator, "close", None)
            if close is not None:
                await sync_to_async(close, thread_sensitive=False)()
