from typing import TYPE_CHECKING

from application.orchestrators.indexing import strategies
from application.orchestrators.indexing.base import AbstractIndexOrchestrator
from application.ports import AbstractDocumentContentReader, AbstractUnitOfWork
from common.lazy_import import LazyImport
from domain.enums import RAGStrategy
from domain.errors import UnsupportedError
from foundation.cryptographer import AbstractCryptographer
from infrastructure.spend_meter import SpendMeter

if TYPE_CHECKING:
    from application.orchestrators.indexing.strategies.graph_indexer import (
        GraphIndexOrchestrator,
    )
else:
    GraphIndexOrchestrator = LazyImport(
        "application.orchestrators.indexing.strategies.graph_indexer",
        obj="GraphIndexOrchestrator",
    )

_STRATEGIES: dict[RAGStrategy, type[AbstractIndexOrchestrator]] = {
    RAGStrategy.NAIVE: strategies.NaiveIndexOrchestrator,
    RAGStrategy.GRAPH: GraphIndexOrchestrator,
}


def build_indexer(
    strategy: RAGStrategy,
    uow: AbstractUnitOfWork,
    cryptographer: AbstractCryptographer,
    content_reader: AbstractDocumentContentReader,
    spend_meter: SpendMeter,
) -> AbstractIndexOrchestrator:
    """Build the indexer registered for `strategy`.

    Args:
        strategy: RAG strategy to build an indexer for.
        uow: Unit of work providing repository access.
        cryptographer: Opens the secrets sealed in the command.
        content_reader: Reads the documents' stored files.
        spend_meter: Charges the run's provider calls to the organisation.

    Raises:
        UnsupportedError: If no indexer is registered for `strategy`.
    """
    if strategy not in _STRATEGIES:
        raise UnsupportedError(that="index strategy", got=strategy)
    return _STRATEGIES[strategy](uow, cryptographer, content_reader, spend_meter)
