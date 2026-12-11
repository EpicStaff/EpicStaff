import abc

from application.commands import RunSearch
from application.orchestrators.base import AbstractOrchestrator
from application.ports import AbstractUnitOfWork
from application.results import SearchResult
from foundation.cryptographer import AbstractCryptographer
from infrastructure.spend_meter import SpendMeter


class AbstractSearchOrchestrator(AbstractOrchestrator[RunSearch, SearchResult], abc.ABC):
    """Search the RAG named in `request` for chunks relevant to the query."""

    def __init__(
        self,
        uow: AbstractUnitOfWork,
        cryptographer: AbstractCryptographer,
        spend_meter: SpendMeter | None = None,
    ):
        super().__init__(uow)
        self.cryptographer = cryptographer
        # Charges the search's embedding and LLM calls to the organisation; None: unmetered.
        self.spend_meter = spend_meter
