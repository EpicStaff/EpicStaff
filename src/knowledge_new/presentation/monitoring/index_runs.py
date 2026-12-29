"""Count the index runs of this process."""

import asyncio
import time
from collections.abc import Coroutine, Generator
from typing import Any

from presentation.monitoring.metrics import (
    INDEXING_DURATION,
    INDEXING_FINISHED,
    INDEXING_IN_PROGRESS,
)


class ObservedIndexRun:
    """An index run that counts itself: in progress while it runs, then finished by outcome.

    It is awaited in place of the run it wraps, so it counts from the moment the run
    really starts, not from the moment it was queued behind an earlier run of its RAG.
    The outcome is `ok`, `error` or `cancelled`.

    `close()` closes the wrapped run, as the task register does for work it drops before
    it started: without it that run would be a coroutine nobody ever awaited.
    """

    def __init__(self, strategy: str, run: Coroutine[Any, Any, None]):
        self._strategy = strategy
        self._run = run

    def __await__(self) -> Generator[Any, None, None]:
        return self._observed().__await__()

    def close(self) -> None:
        self._run.close()

    async def _observed(self) -> None:
        started_at = time.monotonic()
        outcome = "error"
        INDEXING_IN_PROGRESS.labels(strategy=self._strategy).inc()
        try:
            await self._run
            outcome = "ok"
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            INDEXING_IN_PROGRESS.labels(strategy=self._strategy).dec()
            INDEXING_FINISHED.labels(strategy=self._strategy, outcome=outcome).inc()
            INDEXING_DURATION.labels(strategy=self._strategy).observe(time.monotonic() - started_at)
