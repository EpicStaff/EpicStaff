from typing import Any

from domain.enums import RAGStrategy
from domain.models import ChunkingConfig, FoundChunk, SearchConfig, SearchUsage
from presentation.rest.schemas.base import BaseSchema
from pydantic import Field


class IndexInputSchema(BaseSchema):
    document_ids: frozenset[int]
    # The organisation the run's provider calls are charged to; None leaves them unmetered.
    org_id: int | None = None
    embedding_api_key: str | None = None
    llm_api_key: str | None = None
    embedding_extra_headers: dict[str, str] = Field(default_factory=dict)
    llm_extra_headers: dict[str, str] = Field(default_factory=dict)
    embedding_connection: dict[str, str] = Field(default_factory=dict)
    embedding_parameters: dict[str, Any] = Field(default_factory=dict)
    llm_connection: dict[str, str] = Field(default_factory=dict)
    # The LiteLLM argument each key is sent as (`oci_key` for OCI); not a secret.
    embedding_main_secret_argument: str = "api_key"
    llm_main_secret_argument: str = "api_key"
    llm_parameters: dict[str, Any] = Field(default_factory=dict)


class PrechunkInputSchema(BaseSchema):
    document_id: int
    chunking_config: ChunkingConfig


class PrechunkOutputSchema(BaseSchema):
    rag_id: int
    document_id: int
    chunk_count: int


class SearchInputSchema(BaseSchema):
    query: str
    search_config: SearchConfig
    # The organisation and the session the search's provider calls are charged to; an
    # organisation of None leaves the spend limits unchecked.
    org_id: int | None = None
    session_id: int | None = None
    embedding_api_key: str | None = None
    llm_api_key: str | None = None
    embedding_extra_headers: dict[str, str] = Field(default_factory=dict)
    llm_extra_headers: dict[str, str] = Field(default_factory=dict)
    embedding_connection: dict[str, str] = Field(default_factory=dict)
    embedding_parameters: dict[str, Any] = Field(default_factory=dict)
    llm_connection: dict[str, str] = Field(default_factory=dict)
    # The LiteLLM argument each key is sent as (`oci_key` for OCI); not a secret.
    embedding_main_secret_argument: str = "api_key"
    llm_main_secret_argument: str = "api_key"
    llm_parameters: dict[str, Any] = Field(default_factory=dict)


class SearchOutputSchema(BaseSchema):
    result: list[FoundChunk] | str
    usage: SearchUsage = Field(default_factory=SearchUsage)


class MetricsOutputSchema(BaseSchema):
    total_chunks: int
    avg_chunk_size: float


class DocumentChunkingOverrideSchema(BaseSchema):
    document_id: int
    chunking_config: ChunkingConfig


class VisualizationEntitySchema(BaseSchema):
    id: str
    title: str
    type: str | None
    degree: int
    community_ids: list[str]


class VisualizationRelationshipSchema(BaseSchema):
    id: str
    source: str
    target: str
    weight: float


class GraphVisualizationOutputSchema(BaseSchema):
    entities: list[VisualizationEntitySchema]
    relationships: list[VisualizationRelationshipSchema]
    total_entities: int
    total_relationships: int


class EntityDetailOutputSchema(BaseSchema):
    description: str | None


class RelationshipDetailOutputSchema(BaseSchema):
    description: str | None


class GraphTableDataOutputSchema(BaseSchema):
    columns: list[str]
    rows: list[dict[str, object]]
    total: int
    page: int
    page_size: int


class GraphTableSummaryOutputSchema(BaseSchema):
    name: str
    label: str
    count: int


class IndexEstimateInputSchema(BaseSchema):
    document_ids: frozenset[int]
    chunking_overrides: list[DocumentChunkingOverrideSchema] = Field(default_factory=list)


class EmbeddingEstimateSchema(BaseSchema):
    tokens: int
    exact: bool
    cost_usd: float | None


class IndexEstimateOutputSchema(BaseSchema):
    rag_type: RAGStrategy
    document_count: int
    chunk_count: int
    embedding: EmbeddingEstimateSchema


class DocumentIdRewriteInputSchema(BaseSchema):
    # Old document id, as stored in the parquet tables -> the importing side's id.
    document_id_map: dict[str, int] = Field(min_length=1)
