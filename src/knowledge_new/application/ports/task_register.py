import abc
import asyncio
from collections.abc import Coroutine
from typing import Any


class AbstractTaskRegister(abc.ABC):
    @abc.abstractmethod
    def start(self, key: str, work: Coroutine[Any, Any, Any]) -> asyncio.Task:
        """Run `work` as the only task for `key`, once the key's previous task has ended.

        The key's latest task is cancelled, and `work` starts only after every earlier
        task of the key has ended. That keeps two runs of a key apart only as far as a
        task ends after its own cleanup: an orchestrator's `execute` does, as it ends only
        once its `on_cancel`/`on_error` teardown has ended, however often it is cancelled.
        The wait happens inside the returned task: the caller does not wait.
        """

    @abc.abstractmethod
    def cancel(self, key: str) -> bool:
        """Cancel the task for `key`; False when no task for it is running."""
