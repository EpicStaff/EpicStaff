from domain.enums import DocumentStatusEnum, IndexStatusEnum, SlotEnum
from domain.models import GraphDocument, GraphPricingConfig, Rag
from domain.ports.repositories import AbstractGraphRagRepository
from domain.usage import IndexingRunUsage, merge_indexing_usage
from graphrag.config.models.graph_rag_config import GraphRagConfig
from graphrag_storage import StorageConfig
from infrastructure.database.mappers.graph import (
    graph_document_orm_to_graph_document,
    graph_rag_orm_to_graphrag_config,
    graph_rag_orm_to_pricing_config,
    graph_rag_orm_to_rag,
    graph_rag_output_storage_config,
    graph_rag_update_values,
)
from infrastructure.database.models import (
    DocumentMetadata,
    EmbeddingModel,
    GraphRag,
    GraphRagDocument,
    LLMConfig,
    LLMModel,
)
from infrastructure.database.models import EmbeddingConfig as ORMEmbeddingConfig
from infrastructure.database.repositories.base import BaseSQLAlchemyRepositoryMixin
from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.orm import joinedload


class GraphRagSQLAlchemyRepository(BaseSQLAlchemyRepositoryMixin, AbstractGraphRagRepository):
    async def get_rag(self, rag_id: int, *, for_update: bool = False) -> Rag | None:
        statement = select(GraphRag).where(GraphRag.graph_rag_id == rag_id)
        if for_update:
            statement = statement.with_for_update()
        result = await self._session.execute(statement)
        if (data := result.scalar_one_or_none()) is not None:
            return graph_rag_orm_to_rag(data)
        return None

    async def get_interrupted_rags(self) -> list[Rag]:
        result = await self._session.execute(
            select(GraphRag)
            .where(
                or_(
                    GraphRag.rag_status == IndexStatusEnum.PROCESSING,
                    func.cardinality(GraphRag.indexing_document_config_ids) > 0,
                )
            )
            .order_by(GraphRag.graph_rag_id)
            .with_for_update()
        )
        return [graph_rag_orm_to_rag(orm_rag) for orm_rag in result.scalars().all()]

    async def update_rag(self, rag: Rag):
        await self._session.execute(
            update(GraphRag)
            .where(GraphRag.graph_rag_id == rag.id)
            .values(**graph_rag_update_values(rag))
        )

    async def add_indexing_usage(self, rag_id: int, run: IndexingRunUsage):
        # Row lock: two runs finishing together must not both merge into the same stored total.
        stored = await self._session.scalar(
            select(GraphRag.indexing_usage).where(GraphRag.graph_rag_id == rag_id).with_for_update()
        )
        await self._session.execute(
            update(GraphRag)
            .where(GraphRag.graph_rag_id == rag_id)
            .values(indexing_usage=merge_indexing_usage(stored, run))
        )

    async def _get_documents(self, rag_id: int, *conditions) -> list[GraphDocument]:
        result = await self._session.execute(
            select(GraphRagDocument)
            .where(GraphRagDocument.graph_rag_id == rag_id, *conditions)
            .options(
                joinedload(GraphRagDocument.document).joinedload(DocumentMetadata.document_content)
            )
        )
        return [graph_document_orm_to_graph_document(row) for row in result.scalars().all()]

    async def get_documents(self, rag_id: int, ids: frozenset[int]) -> list[GraphDocument]:
        return await self._get_documents(
            rag_id,
            GraphRagDocument.graph_rag_document_id.in_(ids),
        )

    async def get_indexed_documents_excluding(
        self, rag_id: int, ids: frozenset[int]
    ) -> list[GraphDocument]:
        return await self._get_documents(
            rag_id,
            GraphRagDocument.graph_rag_document_id.not_in(ids),
            GraphRagDocument.status == DocumentStatusEnum.COMPLETED,
        )

    async def update_status_of_documents(
        self,
        rag_id: int,
        ids: frozenset[int],
        status: DocumentStatusEnum,
    ):
        await self._session.execute(
            update(GraphRagDocument)
            .where(
                GraphRagDocument.graph_rag_id == rag_id,
                GraphRagDocument.graph_rag_document_id.in_(ids),
            )
            .values(status=status)
        )

    async def record_indexed_content_hashes(
        self,
        rag_id: int,
        content_hashes: dict[int, str | None],
    ):
        for document_id, content_hash in content_hashes.items():
            await self._session.execute(
                update(GraphRagDocument)
                .where(
                    GraphRagDocument.graph_rag_id == rag_id,
                    GraphRagDocument.graph_rag_document_id == document_id,
                )
                .values(indexed_content_hash=content_hash)
            )

    async def has_completed_document(self, rag_id: int) -> bool:
        result = await self._session.execute(
            select(
                exists().where(
                    GraphRagDocument.graph_rag_id == rag_id,
                    GraphRagDocument.status == DocumentStatusEnum.COMPLETED,
                )
            )
        )
        return result.scalar_one()

    async def has_failed_document(self, rag_id: int) -> bool:
        result = await self._session.execute(
            select(
                exists().where(
                    GraphRagDocument.graph_rag_id == rag_id,
                    GraphRagDocument.status == DocumentStatusEnum.FAILED,
                )
            )
        )
        return result.scalar_one()

    async def has_outdated_document(self, rag_id: int) -> bool:
        result = await self._session.execute(
            select(
                exists().where(
                    GraphRagDocument.graph_rag_id == rag_id,
                    GraphRagDocument.status == DocumentStatusEnum.OUTDATED,
                )
            )
        )
        return result.scalar_one()

    async def get_config(self, rag_id: int, slot: SlotEnum | None = None) -> GraphRagConfig | None:
        result = await self._session.execute(
            select(GraphRag)
            .where(GraphRag.graph_rag_id == rag_id)
            .options(
                joinedload(GraphRag.index_config),
                joinedload(GraphRag.llm)
                .joinedload(LLMConfig.model)
                .joinedload(LLMModel.llm_provider),
                joinedload(GraphRag.embedder)
                .joinedload(ORMEmbeddingConfig.model)
                .joinedload(EmbeddingModel.embedding_provider),
            )
        )
        if (rag := result.scalar_one_or_none()) is not None:
            resolved_slot = slot if slot is not None else rag.slot
            return graph_rag_orm_to_graphrag_config(rag, slot=resolved_slot)
        return None

    async def get_output_storage_config(self, rag_id: int) -> StorageConfig | None:
        slot = await self._session.scalar(
            select(GraphRag.slot).where(GraphRag.graph_rag_id == rag_id)
        )
        if slot is None:
            return None
        return graph_rag_output_storage_config(rag_id, slot=slot)

    async def get_pricing_config(self, rag_id: int) -> GraphPricingConfig | None:
        result = await self._session.execute(
            select(GraphRag)
            .where(GraphRag.graph_rag_id == rag_id)
            .options(
                joinedload(GraphRag.llm)
                .joinedload(LLMConfig.model)
                .joinedload(LLMModel.llm_provider),
                joinedload(GraphRag.embedder)
                .joinedload(ORMEmbeddingConfig.model)
                .joinedload(EmbeddingModel.embedding_provider),
            )
        )
        rag = result.scalar_one_or_none()
        if rag is None or None in (rag.llm, rag.embedder):
            return None
        return graph_rag_orm_to_pricing_config(rag)

    async def remove_rag(self, rag_id: int):
        await self._session.execute(
            delete(GraphRagDocument).where(GraphRagDocument.graph_rag_id == rag_id)
        )
        await self._session.execute(delete(GraphRag).where(GraphRag.graph_rag_id == rag_id))
