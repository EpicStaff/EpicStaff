"""In-RAM record of the venv builds that are running, so a stop can call one off.

The manager is one process (see `entrypoint.sh`), so a stop request and the build it
stops meet here, in memory. A restart forgets everything: a venv left `processing` by a
crash has no running build here, and a stop marks it stopped directly.
"""

import asyncio
import contextlib

__all__ = ["STOP_WAIT_SECONDS", "RunningVenvBuilds"]

#: How long a stop waits for a cancelled build to record that it stopped.
STOP_WAIT_SECONDS = 30


class _RunningBuild:
    def __init__(self) -> None:
        self.task: asyncio.Task | None = None
        self.stop_requested = False
        self.settled = asyncio.Event()


class RunningVenvBuilds:
    """The builds in progress, by venv id."""

    def __init__(self) -> None:
        self._builds: dict[int, _RunningBuild] = {}

    def begin(self, venv_id: int) -> None:
        """Record that the builder took this venv, before it claims it.

        Recorded first, so a stop that arrives while the build is being claimed or
        started still finds it.
        """
        self._builds[venv_id] = _RunningBuild()

    def attach(self, venv_id: int, task: asyncio.Task) -> None:
        """Give the build its task, cancelling it at once if a stop came first."""
        build = self._builds[venv_id]
        build.task = task
        if build.stop_requested:
            task.cancel()

    def end(self, venv_id: int) -> None:
        """Forget the build once its outcome is saved, and wake a stop waiting on it."""
        build = self._builds.pop(venv_id, None)
        if build is not None:
            build.settled.set()

    def cancel(self, venv_id: int) -> bool:
        """Call off the running build of this venv without waiting for it to end.

        Returns:
            False when no build of this venv is running here.
        """
        build = self._builds.get(venv_id)
        if build is None:
            return False
        build.stop_requested = True
        if build.task is not None:
            build.task.cancel()
        return True

    async def stop(self, venv_id: int) -> bool:
        """Call off the running build of this venv and wait until it has ended.

        Returns:
            False when no build of this venv is running here.
        """
        build = self._builds.get(venv_id)
        if not self.cancel(venv_id):
            return False
        # Not waited for forever: the build still ends and records it was stopped.
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(build.settled.wait(), timeout=STOP_WAIT_SECONDS)
        return True
