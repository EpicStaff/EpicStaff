import asyncio

from application.orchestrators.base import AbstractOrchestrator


class HeldTeardownOrchestrator(AbstractOrchestrator):
    """A real orchestrator whose teardown a test holds open.

    Its work fails at once with `work_error`, else waits until it is cancelled, or
    returns its result once `finish` is set. `on_cancel` and `on_error` wait for
    `release_teardown`, then raise `teardown_error` if one is given. What it does is
    appended to `log`, prefixed by its name.
    """

    # Every instance, so a test's fixture can release what a failed test left open.
    instances: list["HeldTeardownOrchestrator"] = []

    def __init__(
        self,
        name: str,
        log: list[str],
        *,
        work_error: Exception | None = None,
        teardown_error: Exception | None = None,
    ):
        super().__init__(uow=None)
        self.name = name
        self.log = log
        self.work_error = work_error
        self.teardown_error = teardown_error
        self.started = asyncio.Event()
        self.finish = asyncio.Event()
        self.teardown_started = asyncio.Event()
        self.release_teardown = asyncio.Event()
        # The task the teardown runs in, once it has started.
        self.teardown_task: asyncio.Task | None = None
        HeldTeardownOrchestrator.instances.append(self)

    async def on_execute(self, command) -> str:
        self.log.append(f"{self.name} started")
        self.started.set()
        if self.work_error is not None:
            raise self.work_error
        await self.finish.wait()
        return f"{self.name} result"

    async def on_cancel(self, command) -> None:
        await self._teardown()

    async def on_error(self, command, error: Exception) -> None:
        await self._teardown()

    async def _teardown(self) -> None:
        self.teardown_task = asyncio.current_task()
        self.log.append(f"{self.name} teardown started")
        self.teardown_started.set()
        await self.release_teardown.wait()
        self.log.append(f"{self.name} teardown ended")
        if self.teardown_error is not None:
            raise self.teardown_error

    @classmethod
    def release_all(cls) -> None:
        for orchestrator in cls.instances:
            orchestrator.finish.set()
            orchestrator.release_teardown.set()
        cls.instances.clear()
