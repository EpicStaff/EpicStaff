from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from common.utils import utcnow
from domain.enums import (
    DocumentStatusEnum,
    IndexStatusEnum,
    KnowledgeErrorCode,
    SlotEnum,
)
from domain.errors import KnowledgeError
from pydantic import Field, computed_field
from src.shared.models.base import Entity, ValueObject
from src.shared.models.knowledge_new import (
    CancelRequest,
    ChunkingConfig,
    FoundChunk,
    GraphSearchConfig,
    IndexRequest,
    NaiveSearchConfig,
    PrechunkRequest,
    PrechunkResponse,
    PreviewChunk,
    SearchConfig,
    SearchRequest,
    SearchResponse,
    SearchUsage,
)
from src.shared.spend import SpendLimitReached

__all__ = [
    "CancelRequest",
    "ChunkingConfig",
    "Document",
    "Embedding",
    "EmbeddingConfig",
    "FoundChunk",
    "GraphDocument",
    "GraphPricingConfig",
    "GraphSearchConfig",
    "IndexRequest",
    "IndexedChunk",
    "IndexingFailure",
    "NaiveSearchConfig",
    "PrechunkRequest",
    "PrechunkResponse",
    "PreviewChunk",
    "Rag",
    "SearchConfig",
    "SearchRequest",
    "SearchResponse",
    "SearchUsage",
]


class IndexingFailure(ValueObject):
    """What made an indexing run or a document fail.

    `fields` are those of the domain error behind it (ids, component names, the
    rejected value). The text stored for users is chosen from `code` outside the domain.
    """

    code: KnowledgeErrorCode
    fields: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_error(cls, error: Exception) -> "IndexingFailure":
        """Record a domain error by its code and fields; any other exception as unexpected.

        Exception groups included, a non-domain exception can carry provider responses or
        paths, so nothing of it is kept; the caller logs the raw error.
        """
        if isinstance(error, KnowledgeError):
            return cls(code=error.code, fields=error.fields)
        if isinstance(error, SpendLimitReached):
            return cls(code=KnowledgeErrorCode.SPEND_LIMIT_REACHED)
        return cls(code=KnowledgeErrorCode.UNEXPECTED_ERROR)


class Rag(Entity):
    """A RAG's indexing state.

    `failure` is the failure recorded in this run. `error_message` is the text already
    stored for an earlier one, loaded as is: the domain only clears it. `processed_at`
    is when the last successful indexing run finished; `None` if the RAG was never
    successfully indexed. A failed or cancelled run leaves the earlier index, and its
    stamp, in place: a graph RAG that has an index rebuilds it in its other slot.
    """

    status: IndexStatusEnum
    indexing_document_ids: set[int]
    failure: IndexingFailure | None = None
    error_message: str | None = None
    outdated_reasons: dict[str, str] = Field(default_factory=dict)
    slot: SlotEnum | None = None
    processed_at: datetime | None = None

    def finish_document(self, *ids: int):
        self.indexing_document_ids.difference_update(ids)

    def mark_as_new(self):
        self.status = IndexStatusEnum.NEW
        self._clear_failure()
        self.outdated_reasons.clear()

    def mark_as_processing(self, document_ids: Iterable[int]):
        self.status = IndexStatusEnum.PROCESSING
        self.indexing_document_ids.update(document_ids)
        self._clear_failure()

    def mark_as_completed(self):
        self.status = IndexStatusEnum.COMPLETED

    def mark_as_failed(self, failure: IndexingFailure):
        self.status = IndexStatusEnum.FAILED
        self.failure = failure
        self.error_message = None

    def mark_as_outdated(self, **reasons: str):
        self.status = IndexStatusEnum.OUTDATED
        self.outdated_reasons.update(reasons)

    def mark_as_partial(self):
        self.status = IndexStatusEnum.PARTIAL

    def mark_as_cancelled(self):
        self.status = IndexStatusEnum.CANCELLED
        self._clear_failure()

    def mark_as_interrupted(self):
        """End a run that a service restart cut short.

        The run's claimed documents are released in every case. Only a PROCESSING RAG
        becomes failed: a django_app edit can mark the RAG outdated during a run, and
        that status must survive.
        """
        self.indexing_document_ids.clear()
        if self.status == IndexStatusEnum.PROCESSING:
            self.mark_as_failed(IndexingFailure(code=KnowledgeErrorCode.INDEXING_INTERRUPTED))

    def _clear_failure(self):
        self.failure = None
        self.error_message = None


class IndexedChunk(PreviewChunk):
    """A `PreviewChunk` paired with its embedding vector."""

    vector: list[float]


class Document(Entity):
    """A file tracked through chunking and indexing.

    `failure` and `error_message` follow the same rule as on `Rag`.
    """

    name: str = Field(frozen=True)
    # Where the file's bytes are stored; an `AbstractDocumentContentReader` reads them.
    content_key: str = Field(frozen=True)
    # SHA-256 of the file's bytes; None where the document was not loaded with it.
    content_hash: str | None = Field(default=None, frozen=True)
    config: ChunkingConfig = Field(frozen=True)
    last_indexing_config: ChunkingConfig | None = None
    # The `content_hash` of the file the last successful indexing read.
    indexed_content_hash: str | None = None
    status: DocumentStatusEnum
    preview_chunks: list[PreviewChunk] = Field(default_factory=list)
    indexed_chunks: list[IndexedChunk] = Field(default_factory=list)
    failure: IndexingFailure | None = None
    error_message: str | None = None
    processed_at: datetime | None = None

    @computed_field
    def extension(self) -> str:
        return Path(self.name).suffix

    def has_config_changed(self) -> bool:
        return self.last_indexing_config is not None and self.config != self.last_indexing_config

    def mark_as_processing(self):
        self.status = DocumentStatusEnum.PROCESSING
        self.failure = None
        self.error_message = None

    def mark_as_completed(self, chunks: list[IndexedChunk]):
        self.status = DocumentStatusEnum.COMPLETED
        self.preview_chunks = []
        self.indexed_chunks = chunks
        self.last_indexing_config = self.config.model_copy(deep=True)
        self.indexed_content_hash = self.content_hash
        self.processed_at = utcnow()

    def mark_as_failed(self, failure: IndexingFailure):
        self.status = DocumentStatusEnum.FAILED
        self.failure = failure
        self.error_message = None
        # Stamp on failure too: `processed_at` is "when the last indexing run touched this
        # document", regardless of outcome. Migration 0324 backfilled historical `failed_at`
        # into `processed_at`; stamping here keeps fresh failures consistent with that.
        self.processed_at = utcnow()


class GraphDocument(Entity):
    """A file of a GraphRAG, located but not yet read: its text is extracted when indexed."""

    name: str
    # File extension with its dot, such as `.pdf`, which picks the text extractor.
    extension: str
    # Where the file's bytes are stored; an `AbstractDocumentContentReader` reads them.
    content_key: str
    # SHA-256 of the file's bytes; None where the document was not loaded with it.
    content_hash: str | None = None
    created_at: datetime
    status: str


class EmbeddingConfig(ValueObject):
    """Configuration for an embedding provider client.

    `parameters` (dimensions, task_type...), `connection`, `main_secret_argument` and
    `extra_headers` come with each request: the settings the model catalog allows, the
    resolved connection and headers, which can hold secrets and stay out of repr, and the
    LiteLLM argument the API key is sent as.
    """

    provider: str
    model: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    connection: dict[str, str] = Field(default_factory=dict, repr=False)
    main_secret_argument: str = "api_key"
    extra_headers: dict[str, str] = Field(default_factory=dict, repr=False)
    extra: dict = Field(default_factory=dict)


class Embedding(ValueObject):
    """An embedding vector with the provider-reported tokens the call consumed."""

    vector: list[float]
    tokens: int


class GraphPricingConfig(ValueObject):
    """The settings of a GraphRAG needed to price its actual LLM and embedding usage."""

    embedding: EmbeddingConfig
    llm_provider: str
    llm_model: str
    input_cost_per_token: float | None = None
    output_cost_per_token: float | None = None
