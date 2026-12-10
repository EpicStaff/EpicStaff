"""Shutdown stops the trigger config listener within a bound, then closes Redis."""

import asyncio
from unittest.mock import MagicMock, patch

from loguru import logger

from app import main as main_module
from app.main import lifespan


class _Listener:
    """Stands in for `TriggerConfigListener.run`; with `stuck` set, a cancel does not stop it
    until `release` is set, the way closing a subscription on a dead socket hangs."""

    def __init__(self, stuck: bool = False):
        self.started = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.release = asyncio.Event()
        self.finished = asyncio.Event()
        self._stuck = stuck

    async def run(self) -> None:
        # Patched onto the class as this bound method, so the real listener is not passed.
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            if self._stuck:
                await self.release.wait()
            raise
        finally:
            self.finished.set()


async def _run_lifespan(listener: _Listener, timeout: float = 3) -> None:
    async def run():
        async with lifespan(MagicMock()):
            await asyncio.wait_for(listener.started.wait(), timeout=timeout)

    with patch("app.main.TriggerConfigListener.run", new=listener.run):
        await asyncio.wait_for(run(), timeout=timeout)


async def test_shutdown_cancels_the_listener_and_closes_redis(lifespan_dependencies):
    listener = _Listener()

    await _run_lifespan(listener)

    assert listener.cancelled.is_set()
    assert listener.finished.is_set()
    lifespan_dependencies.assert_awaited_once()


async def test_shutdown_goes_on_within_the_bound_when_the_listener_is_stuck(
    lifespan_dependencies, monkeypatch
):
    monkeypatch.setattr(main_module, "LISTENER_SHUTDOWN_TIMEOUT_SECONDS", 0.2)
    listener = _Listener(stuck=True)
    logged: list[str] = []
    sink_id = logger.add(logged.append, level="WARNING", format="{message}")
    try:
        await _run_lifespan(listener, timeout=2)
    finally:
        logger.remove(sink_id)
        listener.release.set()

    assert listener.cancelled.is_set()
    lifespan_dependencies.assert_awaited_once()
    assert any("still stopping after 0.2s" in line for line in logged)
    await asyncio.wait_for(listener.finished.wait(), timeout=3)
