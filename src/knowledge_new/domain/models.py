from collections.abc import Iterable
from pathlib import Path
from typing import Any

from domain.enums import (
    DocumentStatusEnum,
    EmbedderProviderEnum,
    IndexStatusEnum,
    SlotEnum,
)
from domain.errors import ArtifactStorageError, KnowledgeError, RepositoryError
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


_INDEXING_SERVER_ERROR_MESSAGE = "Indexing failed because of a server error."


def _indexing_failure_message(error: Exception | str) -> str:
    """Return the stored, user-facing text of an indexing failure.

    A domain error's message is written for users, except for the errors that name
    internals (a repository call, a storage prefix). Those and any other exception,
    exception groups included, can carry provider responses or paths, so they are
    replaced by a fixed fact; the caller logs the raw error.
    """
    if isinstance(error, RepositoryError | ArtifactStorageError):
        return _INDEXING_SERVER_ERROR_MESSAGE
    if isinstance(error, str | KnowledgeError):
        return str(error)
    return _INDEXING_SERVER_ERROR_MESSAGE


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
        self.error_message = _indexing_failure_message(error)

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
    content: bytes = Field(frozen=True)
    config: ChunkingConfig = Field(frozen=True)
    last_indexing_config: ChunkingConfig | None = None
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

    def mark_as_failed(self, error: Exception | str):
        self.status = DocumentStatusEnum.FAILED
        self.error_message = _indexing_failure_message(error)


class EmbeddingConfig(ValueObject):
    """Configuration for an embedding provider client.

    `parameters` (dimensions, task_type...), `connection` and `extra_headers` come with each
    request: the settings the model catalog allows, and the resolved connection and headers,
    which can hold secrets and stay out of repr.
    """

    provider: EmbedderProviderEnum
    model: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    connection: dict[str, str] = Field(default_factory=dict, repr=False)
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
