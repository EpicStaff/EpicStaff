"""In-RAM places for the venv builds the scheduled builder runs, shared fairly.

A build can run for hours, or never end (a source distribution whose build code hangs),
so the builder does not wait for one before starting the next. Each organization gets
at most one place, and all of them together at most `limit`: one organization's builds,
however many or however long, leave the other organizations theirs.
"""

import asyncio
from collections.abc import Awaitable, Callable

from loguru import logger

from manager.domain.models import Venv

__all__ = ["VenvBuildSlots"]


class VenvBuildSlots:
    """The builds the scheduled builder has started and not yet seen end.

    Lives as long as the builder, not one of its ticks: a tick only starts builds, and a
    later tick must still see the ones running.
    """

    def __init__(self, limit: int) -> None:
        self._limit = limit
        # Held here so the event loop's weak reference is not the only one to a build.
        self._builds: dict[int, asyncio.Task] = {}
        # A venv's scope is opaque and one per tenant; the system venvs share None.
        self._busy_scopes: set[str | None] = set()

    def try_start(self, venv: Venv, build: Callable[[Venv], Awaitable[None]]) -> bool:
        """Start `build(venv)` in the background if the venv may take a place now.

        Returns:
            False, starting nothing, when this venv is already being built, its
            organization has a build running, or every place is taken.
        """
        # Captured now: a client may move the venv to another scope while it builds.
        scope = venv.scope
        if (
            venv.id in self._builds
            or scope in self._busy_scopes
            or len(self._builds) >= self._limit
        ):
            return False
        self._busy_scopes.add(scope)
        self._builds[venv.id] = asyncio.create_task(self._run(venv, scope, build))
        return True

    async def _run(
        self, venv: Venv, scope: str | None, build: Callable[[Venv], Awaitable[None]]
    ) -> None:
        try:
            await build(venv)
        except Exception:
            # Nothing awaits this task, so an error not logged here would be lost.
            logger.exception("Building venv {} failed", venv.id)
        finally:
            del self._builds[venv.id]
            self._busy_scopes.discard(scope)

    async def close(self) -> None:
        """Cancel every build still running and wait until each has ended."""
        builds = list(self._builds.values())
        for build in builds:
            build.cancel()
        await asyncio.gather(*builds, return_exceptions=True)
