import abc
from typing import Never

from application.commands import RunIndex
from application.orchestrators.base import AbstractOrchestrator
from application.ports import AbstractDocumentContentReader, AbstractUnitOfWork
from foundation.cryptographer import AbstractCryptographer
from infrastructure.spend_meter import SpendMeter


class AbstractIndexOrchestrator(AbstractOrchestrator[RunIndex, Never], abc.ABC):
    """Abstract base for indexing a RAG's documents into searchable chunks."""

    def __init__(
        self,
        uow: AbstractUnitOfWork,
        cryptographer: AbstractCryptographer,
        content_reader: AbstractDocumentContentReader,
        spend_meter: SpendMeter | None = None,
    ):
        super().__init__(uow)
        self.cryptographer = cryptographer
        self.content_reader = content_reader
        # Charges the run's embedding and LLM calls to the organisation; None: unmetered.
        self.spend_meter = spend_meter
