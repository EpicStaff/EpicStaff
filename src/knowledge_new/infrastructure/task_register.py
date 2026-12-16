import asyncio
from collections.abc import Coroutine
from typing import Any

__all__ = ["TaskRegister"]

from application.ports.task_register import AbstractTaskRegister


class TaskRegister(AbstractTaskRegister):
    """Runs at most one task per key at a time, within this process.

    Every task of a key that has not ended yet is kept, the latest last. A new task waits
    for all of them, not only for the latest: a superseded task may end before the task
    it waited for (it is cancelled while it waits, or before it ever ran), so waiting for
    the latest alone would let the new task start while an older one still tears down.
    """

    def __init__(self):
        self._tasks: dict[str, list[asyncio.Task]] = {}

    def start(self, key: str, work: Coroutine[Any, Any, Any]) -> asyncio.Task:
        predecessors = self._tasks.get(key, [])
        if predecessors:
            self._cancel_once(predecessors[-1])
        task = asyncio.create_task(self._run_after(set(predecessors), work))
        self._tasks.setdefault(key, []).append(task)
        task.add_done_callback(lambda _: self._forget(key, task, work))
        return task

    def cancel(self, key: str) -> bool:
        tasks = self._tasks.get(key)
        if not tasks or tasks[-1].done():
            return False
        self._cancel_once(tasks[-1])
        return True

    @staticmethod
    async def _run_after(predecessors: set[asyncio.Task], work: Coroutine[Any, Any, Any]) -> Any:
        if predecessors:
            # `wait`, not `await`: when this task is cancelled while it waits, awaiting a
            # predecessor would cancel that predecessor a second time.
            await asyncio.wait(predecessors)
        return await work

    @staticmethod
    def _cancel_once(task: asyncio.Task) -> None:
        # An orchestrator's task holds every cancel until its teardown has ended, so for it
        # a second cancel changes nothing. The register takes any coroutine, though, and
        # one that tears down under a bare `asyncio.shield` would end at a second cancel
        # while that teardown goes on, and the key's next task would start over it.
        if not task.cancelling():
            task.cancel()

    def _forget(self, key: str, task: asyncio.Task, work: Coroutine[Any, Any, Any]) -> None:
        # A task cancelled while it waited, or before it ran, never awaited its work.
        work.close()
        tasks = self._tasks[key]
        tasks.remove(task)
        if not tasks:
            del self._tasks[key]
