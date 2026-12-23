from application.ports.unit_of_work import AbstractUnitOfWork
from domain.models import Rag
from domain.ports.repositories import AbstractGraphRagRepository, AbstractNaiveRagRepository
from loguru import logger

__all__ = ["InterruptedIndexingRecovery"]


class InterruptedIndexingRecovery:
    """Ends the index runs that a service restart cut short.

    An index run lives in memory, so after a restart nothing finishes it: its RAG stays
    PROCESSING, can be neither cancelled nor deleted, and its documents stay PROCESSING.
    """

    def __init__(self, uow: AbstractUnitOfWork):
        self._uow = uow

    async def execute(self) -> None:
        async with self._uow:
            naive_ids = await self._interrupt_rags(self._uow.naive_rag_repo)
            await self._uow.naive_rag_repo.reset_processing_documents()
            await self._uow.commit()
        async with self._uow:
            graph_ids = await self._interrupt_rags(self._uow.graph_rag_repo)
            await self._uow.commit()
        if naive_ids:
            logger.warning("Recovered interrupted indexing of naive RAGs {}", naive_ids)
        if graph_ids:
            logger.warning("Recovered interrupted indexing of graph RAGs {}", graph_ids)

    @staticmethod
    async def _interrupt_rags(
        repo: AbstractNaiveRagRepository | AbstractGraphRagRepository,
    ) -> list[int]:
        rags: list[Rag] = await repo.get_interrupted_rags()
        for rag in rags:
            rag.mark_as_interrupted()
            await repo.update_rag(rag)
        return [rag.id for rag in rags]
