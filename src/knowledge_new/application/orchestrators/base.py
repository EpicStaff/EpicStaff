import abc
import asyncio
from typing import Any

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
        try:
            return await self.on_execute(command)
        except asyncio.CancelledError:
            logger.info("{} cancelled for command {}.", type(self).__name__, command)
            await asyncio.shield(self.on_cancel(command))
            raise
        except RepositoryError as e:
            logger.exception("{} failed during DB access: {}", type(self).__name__, e)
            raise
        except Exception as e:
            # The command names the RAG and documents; on_error may store only a fixed
            # fact for users, so this line is where the raw error is kept.
            log_failure(
                e, "{} refused {}", "{} failed during execution of {}", type(self).__name__, command
            )
            await asyncio.shield(self.on_error(command, e))
            raise

    @abc.abstractmethod
    async def on_execute(self, command: TCommand) -> TResult:
        pass

    async def on_cancel(self, command: TCommand):
        pass

    async def on_error(self, command: TCommand, error: Exception):
        pass
