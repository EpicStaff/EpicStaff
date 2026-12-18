import abc
from typing import TYPE_CHECKING

from domain.enums import (
    DocumentStatusEnum,
    FileExtensionEnum,
    SlotEnum,
)
from domain.models import (
    Document,
    EmbeddingConfig,
    FoundChunk,
    GraphDocument,
    GraphPricingConfig,
    IndexedChunk,
    PreviewChunk,
    Rag,
)
from domain.usage import IndexingRunUsage

if TYPE_CHECKING:
    from graphrag.config.models.graph_rag_config import GraphRagConfig
    from graphrag_storage import StorageConfig


class AbstractNaiveRagRepository(abc.ABC):
    """Abstract repository for naive RAG persistence operations."""

    @abc.abstractmethod
    async def get_rag(self, rag_id: int, *, for_update: bool = False) -> Rag | None:
        """Return the `Rag` aggregate identified by `rag_id`, or `None` if not found.

        Args:
            rag_id: Primary key of the RAG collection.
            for_update: Lock the RAG row until the transaction ends. A run claims its
                documents under this lock, and django_app takes the same lock before it
                changes a document's file, so neither sees the other half done.
        """

    @abc.abstractmethod
    async def update_rag(self, rag: Rag):
        """Persist `rag`'s current status and `indexing_document_ids`.

        Args:
            rag: The `Rag` aggregate.
        """

    @abc.abstractmethod
    async def add_indexing_usage(self, rag_id: int, run: IndexingRunUsage):
        """Record `run` as the RAG's last run and add it to the RAG's total usage.

        Args:
            rag_id: Primary key of the RAG collection.
            run: What the finished, failed or cancelled index run consumed.
        """

    @abc.abstractmethod
    async def get_interrupted_rags(self) -> list[Rag]:
        """Lock and return the RAGs a service restart left mid-run, ordered by id.

        A RAG qualifies when its status is PROCESSING or it still lists documents
        being indexed. Rows in the recycle bin are included, as this service's ORM does
        not filter them: a restored RAG must not come back stuck.
        """

    @abc.abstractmethod
    async def reset_processing_documents(self) -> None:
        """Move every PROCESSING document of every RAG out of that status.

        The status from before the run is not stored, so it is inferred: a document that
        was never indexed becomes NEW, any other OUTDATED. A document that had failed
        becomes new or outdated too; the next run indexes it either way.
        """

    @abc.abstractmethod
    async def get_embedding_config(self, rag_id: int) -> EmbeddingConfig | None:
        """Return the `EmbeddingConfig` for `rag_id`, or `None` if not found.

        Args:
            rag_id: Primary key of the RAG collection.
        """

    @abc.abstractmethod
    async def get_document(self, rag_id: int, document_id: int) -> Document | None:
        """Return `Document` identified by `document_id` within `rag_id`, or `None` if not found.

        Args:
            rag_id: Primary key of the RAG collection.
            document_id: Primary key of the document.
        """

    @abc.abstractmethod
    async def get_documents(self, rag_id: int, ids: frozenset[int]) -> list[Document]:
        """Return all `Document` objects belonging to `rag_id`.

        Args:
            rag_id: Primary key of the RAG collection.
            ids: Primary keys of the document configs.
        """

    @abc.abstractmethod
    async def has_completed_document(self, rag_id: int) -> bool:
        """Return True if `rag_id` has at least one document with COMPLETED status.

        Args:
            rag_id: Primary key of the RAG collection.
        """

    @abc.abstractmethod
    async def has_failed_document(self, rag_id: int) -> bool:
        """Return True if `rag_id` has at least one document with FAILED status.

        Args:
            rag_id: Primary key of the RAG collection.
        """

    @abc.abstractmethod
    async def has_outdated_document(self, rag_id: int) -> bool:
        """Return True if `rag_id` has at least one document with OUTDATED status.

        Args:
            rag_id: Primary key of the RAG collection.
        """

    @abc.abstractmethod
    async def save_preview_chunks(self, document_id: int, chunks: list[PreviewChunk]):
        """Persist `chunks` as preview chunks for `document_id`, replacing any existing preview.

        Args:
            document_id: Primary key of the document.
            chunks: Preview chunks to persist.
        """

    @abc.abstractmethod
    async def save_indexed_chunks(self, document_id: int, chunks: list[IndexedChunk]):
        """Persist `chunks` as indexed (vector-searchable) chunks for `document_id`.

        Args:
            document_id: Primary key of the document.
            chunks: Indexed chunks to persist.
        """

    @abc.abstractmethod
    async def update_document(self, rag_id: int, document: Document):
        """Persist mutations on `document` within the RAG collection `rag_id`.

        Args:
            rag_id: Primary key of the RAG collection.
            document: Document instance carrying the updated state.
        """

    @abc.abstractmethod
    async def search_chunks(
        self,
        rag_id: int,
        vector: list[float],
        limit: int,
        similarity_threshold: float,
    ) -> list[FoundChunk]:
        """Return the top-`limit` chunks whose embedding is within `similarity_threshold` of `vector`.

        Args:
            rag_id: Primary key of the RAG collection to search within.
            vector: Query embedding to compare against stored chunk embeddings.
            limit: Maximum number of chunks to return.
            similarity_threshold: Maximum distance threshold for a chunk to be included.
        """

    @abc.abstractmethod
    async def get_document_content_key(
        self, rag_id: int, document_id: int
    ) -> tuple[str, FileExtensionEnum]:
        """Return where the file of `document_id` within RAG collection `rag_id` is stored, and its extension.

        Args:
            rag_id: Primary key of the RAG collection.
            document_id: Primary key of the document (config) whose file to locate.
        """


class AbstractGraphRagRepository(abc.ABC):
    @abc.abstractmethod
    async def get_rag(self, rag_id: int, *, for_update: bool = False) -> Rag | None:
        """Return the `Rag` aggregate identified by `rag_id`, or `None` if not found.

        Args:
            rag_id: Primary key of the RAG collection.
            for_update: Lock the RAG row until the transaction ends. A run claims its
                documents under this lock, and django_app takes the same lock before it
                changes a document's file, so neither sees the other half done.
        """

    @abc.abstractmethod
    async def update_rag(self, rag: Rag):
        """Persist `rag`'s current status and `indexing_document_ids`.

        Args:
            rag: The `Rag` aggregate.
        """

    @abc.abstractmethod
    async def add_indexing_usage(self, rag_id: int, run: IndexingRunUsage):
        """Record `run` as the RAG's last run and add it to the RAG's total usage.

        Args:
            rag_id: Primary key of the RAG collection.
            run: What the finished, failed or cancelled index run consumed.
        """

    @abc.abstractmethod
    async def get_interrupted_rags(self) -> list[Rag]:
        """Lock and return the RAGs a service restart left mid-run, ordered by id.

        A RAG qualifies when its status is PROCESSING or it still lists documents
        being indexed. Rows in the recycle bin are included, as this service's ORM does
        not filter them: a restored RAG must not come back stuck.
        """

    @abc.abstractmethod
    async def get_documents(self, rag_id: int, ids: frozenset[int]) -> list[GraphDocument]:
        """Return the documents with the given `ids` within `rag_id`; their files are not read.

        Args:
            rag_id: Primary key of the GraphRAG collection.
            ids: Primary keys of the documents to retrieve.
        """

    @abc.abstractmethod
    async def get_indexed_documents_excluding(
        self, rag_id: int, ids: frozenset[int]
    ) -> list[GraphDocument]:
        pass

    @abc.abstractmethod
    async def get_config(
        self, rag_id: int, slot: SlotEnum | None = None
    ) -> "GraphRagConfig | None":
        """Return a fully-populated `GraphRagConfig` assembled from the DB records for `rag_id`.

        When `slot` is provided the config is built for that slot, overriding the slot
        stored on the DB row.  This ensures the `GraphRagConfig` constructor runs its
        `@model_validator`, which populates `vector_store.index_schema`.

        Args:
            rag_id: Primary key of the GraphRAG collection.
            slot: Optional slot override; when None the active slot from the DB row is used.
        """

    @abc.abstractmethod
    async def get_output_storage_config(self, rag_id: int) -> "StorageConfig | None":
        """Return the storage config of the active slot's index output, or `None` if no such RAG.

        Unlike `get_config`, this needs neither the LLM nor the embedder, so an index
        stays readable after either config has been deleted.

        Args:
            rag_id: Primary key of the GraphRAG collection.
        """

    @abc.abstractmethod
    async def get_pricing_config(self, rag_id: int) -> GraphPricingConfig | None:
        """Return the settings that price the actual usage of `rag_id`, or `None` if unset.

        Args:
            rag_id: Primary key of the GraphRAG collection.
        """

    @abc.abstractmethod
    async def update_status_of_documents(
        self,
        rag_id: int,
        ids: frozenset[int],
        status: DocumentStatusEnum,
    ):
        """Persist status of `documents` within the RAG collection `rag_id`.

        Args:
            rag_id: Primary key of the GraphRAG collection.
            ids: Primary keys of the documents to retrieve.
            status: Status of document.
        """

    @abc.abstractmethod
    async def record_indexed_content_hashes(
        self,
        rag_id: int,
        content_hashes: dict[int, str | None],
    ):
        """Record, per document of the RAG `rag_id`, the content hash a build read.

        Args:
            rag_id: Primary key of the GraphRAG collection.
            content_hashes: Content hash of each document read, by document primary key.
        """

    @abc.abstractmethod
    async def has_completed_document(self, rag_id: int) -> bool:
        """Return True if `rag_id` has at least one document with COMPLETED status.

        Args:
            rag_id: Primary key of the GraphRAG collection.
        """

    @abc.abstractmethod
    async def has_failed_document(self, rag_id: int) -> bool:
        """Return True if `rag_id` has at least one document with FAILED status.

        Args:
            rag_id: Primary key of the GraphRAG collection.
        """

    @abc.abstractmethod
    async def has_outdated_document(self, rag_id: int) -> bool:
        """Return True if `rag_id` has at least one document with OUTDATED status.

        Args:
            rag_id: Primary key of the GraphRAG collection.
        """

    @abc.abstractmethod
    async def remove_rag(self, rag_id: int):
        """Delete the GraphRAG collection `rag_id` and all its DB records.

        Args:
            rag_id: Primary key of the GraphRAG collection.
        """
