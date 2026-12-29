"""Count the event streams this process holds open."""

from collections.abc import AsyncGenerator
from contextlib import aclosing

from presentation.monitoring.metrics import OPEN_STREAMS


async def counted_sse_stream[Message](
    stream: AsyncGenerator[Message],
) -> AsyncGenerator[Message]:
    """Pass `stream` on, counted as an open SSE stream from its first read until it ends.

    A stream that is never read is never counted. `stream` is closed with this generator,
    so its own cleanup runs when the client leaves, not when it is garbage-collected.
    """
    with OPEN_STREAMS.labels(kind="sse").track_inprogress():
        async with aclosing(stream):
            async for message in stream:
                yield message
