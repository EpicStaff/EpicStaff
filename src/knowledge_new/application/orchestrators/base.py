import abc
import asyncio
from collections.abc import Coroutine
from typing import Any, Never

from application.ports.unit_of_work import AbstractUnitOfWork
from domain.errors import KnowledgeError, RepositoryError
from loguru import logger
from src.shared.spend import SpendLimitReached


def log_failure(error: Exception, refused: str, failed: str, *args: object) -> None:
    """Log why a run failed: a refusal at WARNING, anything else with its traceback.

    A refusal is a `KnowledgeError` that isn't `server_side` or a reached spend limit: the
    caller's input, a resource state or the organisation's limit refused the run, not a
    fault of this service. Its traceback is logged
    only when it wraps a library error.

    Args:
        refused: Loguru template for `args`, followed by the error and its code.
        failed: Loguru template for `args`, followed by the error.
    """
    if isinstance(error, KnowledgeError) and not error.server_side:
        logger.opt(exception=error if error.__cause__ else None).bind(fields=error.fields).warning(
            refused + ": {} ({})", *args, error, error.code.value
        )
    elif isinstance(error, SpendLimitReached):
        logger.warning(refused + ": {} ({})", *args, error, error.period)
    else:
        logger.exception(failed + ": {}", *args, error)


class AbstractOrchestrator[TCommand, TResult](abc.ABC):
    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow
        self.state: dict[str, Any] = {}

    async def execute(self, command: TCommand) -> TResult:
        """Run `on_execute`; on a cancel or an error, run its teardown to the end first.

        The task running this ends only after `on_cancel`/`on_error` has ended, however
        often it is cancelled meanwhile: see `_tear_down`.
        """
        try:
            return await self.on_execute(command)
        except asyncio.CancelledError as cancel:
            logger.info("{} cancelled for command {}.", type(self).__name__, command)
            await self._tear_down(self.on_cancel(command), cancel)
        except RepositoryError as e:
            logger.exception("{} failed during DB access: {}", type(self).__name__, e)
            raise
        except Exception as e:
            # The command names the RAG and documents; on_error may store only a fixed
            # fact for users, so this line is where the raw error is kept.
            log_failure(
                e, "{} refused {}", "{} failed during execution of {}", type(self).__name__, command
            )
            await self._tear_down(self.on_error(command, e), e)

    async def _tear_down(
        self, teardown: Coroutine[Any, Any, None], run_error: BaseException
    ) -> Never:
        """Run `teardown` to its end, then end the run by raising.

        Under a bare `asyncio.shield`, a cancel of this task ends it at once while the
        shielded teardown goes on, so whatever waits for this task (the next index run of
        the RAG) would start over a teardown that still clears storage and writes the RAG
        row. Here the teardown runs as its own task, and every cancel that arrives while it
        runs is held until it has ended. A teardown stuck on storage or database I/O holds
        this task, and every later run of its key, for as long as that I/O blocks, which
        only the clients' own timeouts bound. At shutdown the loop cancels the teardown
        task too, so it ends as soon as the teardown gives way to the cancel.

        Raises:
            CancelledError: The run was cancelled, or a cancel arrived during the
                teardown, or the teardown itself was cancelled. A cancel always wins: an
                asyncio canceller expects the task to end cancelled. A teardown error is
                then only logged.
            Exception: What the teardown raised, else `run_error`; `run_error` is the
                teardown error's context.
        """
        teardown_task = asyncio.create_task(teardown)
        cancel = run_error if isinstance(run_error, asyncio.CancelledError) else None
        while not teardown_task.done():
            try:
                # `wait`, not `await`: a cancel of this task leaves the teardown task alone.
                await asyncio.wait({teardown_task})
            except asyncio.CancelledError as arrived:
                cancel = cancel or arrived
        if cancel is None:
            teardown_task.result()
            raise run_error
        if not teardown_task.cancelled() and (teardown_error := teardown_task.exception()):
            logger.opt(exception=teardown_error).error(
                "{} could not tear down a cancelled run: {}", type(self).__name__, teardown_error
            )
        raise cancel

    @abc.abstractmethod
    async def on_execute(self, command: TCommand) -> TResult:
        pass

    async def on_cancel(self, command: TCommand):
        pass

    async def on_error(self, command: TCommand, error: Exception):
        pass
