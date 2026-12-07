from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from domain.enums import (
    DocumentStatusEnum,
    IndexStatusEnum,
    SlotEnum,
)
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


class Rag(Entity):
    status: IndexStatusEnum
    indexing_document_ids: set[int]
    error_message: str | None = None
    outdated_reasons: dict[str, str] = Field(default_factory=dict)
    slot: SlotEnum | None = None

    def finish_document(self, *ids: int):
        self.indexing_document_ids.difference_update(ids)

    def mark_as_new(self):
        self.status = IndexStatusEnum.NEW
        self.error_message = None
        self.outdated_reasons.clear()

    def mark_as_processing(self, document_ids: Iterable[int]):
        self.status = IndexStatusEnum.PROCESSING
        self.indexing_document_ids.update(document_ids)
        self.error_message = None

    def mark_as_completed(self):
        self.status = IndexStatusEnum.COMPLETED

    def mark_as_failed(self, error: Exception | str):
        self.status = IndexStatusEnum.FAILED
        if isinstance(error, BaseExceptionGroup):
            sub_details = "; ".join(f"{type(e).__name__}: {e}" for e in error.exceptions)
            self.error_message = (
                f"{error.message} [{sub_details}]" if sub_details else error.message
            )
        else:
            self.error_message = str(error)

    def mark_as_outdated(self, **reasons: str):
        self.status = IndexStatusEnum.OUTDATED
        self.outdated_reasons.update(reasons)

    def mark_as_partial(self):
        self.status = IndexStatusEnum.PARTIAL

    def mark_as_cancelled(self):
        self.status = IndexStatusEnum.CANCELLED
        self.error_message = None


class IndexedChunk(PreviewChunk):
    """A `PreviewChunk` paired with its embedding vector."""

    vector: list[float]


class Document(Entity):
    """A file tracked through chunking and indexing."""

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
    error_message: str | None = None

    @computed_field
    def extension(self) -> str:
        return Path(self.name).suffix

    def has_config_changed(self) -> bool:
        return self.last_indexing_config is not None and self.config != self.last_indexing_config

    def mark_as_processing(self):
        self.status = DocumentStatusEnum.PROCESSING
        self.error_message = None

    def mark_as_completed(self, chunks: list[IndexedChunk]):
        self.status = DocumentStatusEnum.COMPLETED
        self.preview_chunks = []
        self.indexed_chunks = chunks
        self.last_indexing_config = self.config.model_copy(deep=True)
        self.indexed_content_hash = self.content_hash

    def mark_as_failed(self, error: Exception | str):
        self.status = DocumentStatusEnum.FAILED
        self.error_message = str(error)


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
