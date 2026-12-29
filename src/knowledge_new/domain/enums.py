from enum import StrEnum

from src.shared.enums.knowledge_new import (
    ChunkStrategyEnum,
    DocumentStatusEnum,
    GraphOutputTableEnum,
    GraphSearchMethodEnum,
    GraphTableSearchScope,
    RAGStrategy,
)

__all__ = [
    "ChunkStrategyEnum",
    "DocumentErrorCode",
    "DocumentStatusEnum",
    "EmbeddingPurpose",
    "FileExtensionEnum",
    "GraphOutputTableEnum",
    "GraphSearchMethodEnum",
    "GraphTableSearchScope",
    "IndexStatusEnum",
    "KnowledgeErrorCode",
    "RAGStrategy",
]


class DocumentErrorCode(StrEnum):
    CHUNKING_FAILED = "chunking_failed"
    NO_CHUNKS_PRODUCED = "no_chunks_produced"
    EMBEDDING_FAILED = "embedding_failed"
    EMBEDDER_AUTH = "embedder_auth"
    EMBEDDER_RATE_LIMIT = "embedder_rate_limit"
    UNKNOWN = "unknown"
    NONE = "none"


class KnowledgeErrorCode(StrEnum):
    """What failed, one stable value per domain error and per recorded indexing failure.

    Logged with the error and recorded on a failed RAG or document; the text a user reads
    is chosen from it outside the domain. Never rename a value when wording changes.
    """

    UNSUPPORTED = "unsupported"
    INCOMPLETE_TABLE_FILTER = "incomplete_table_filter"
    FILE_TEXT_EXTRACTION_FAILED = "file_text_extraction_failed"
    CHUNKING_FAILED = "chunking_failed"
    EMBEDDING_FAILED = "embedding_failed"
    EMBEDDER_RATE_LIMIT = "embedder_rate_limit"
    SECRET_DECRYPT_FAILED = "secret_decrypt_failed"
    REPOSITORY_FAILED = "repository_failed"
    NO_CHUNKS_PRODUCED = "no_chunks_produced"
    EMBEDDING_CONFIG_NOT_FOUND = "embedding_config_not_found"
    DOCUMENT_NOT_FOUND = "document_not_found"
    RAG_HAS_NO_DOCUMENTS = "rag_has_no_documents"
    GRAPH_RAG_CONFIG_NOT_FOUND = "graph_rag_config_not_found"
    CHUNKS_NOT_INDEXED = "chunks_not_indexed"
    GRAPH_NOT_INDEXED = "graph_not_indexed"
    RAG_NOT_FOUND = "rag_not_found"
    OPERATION_NOT_RUNNING = "operation_not_running"
    RAG_IN_PROCESSING = "rag_in_processing"
    RAG_BEING_INDEXED = "rag_being_indexed"
    ENTITY_NOT_FOUND = "entity_not_found"
    RELATIONSHIP_NOT_FOUND = "relationship_not_found"
    INVALID_ARTIFACT_ARCHIVE = "invalid_artifact_archive"
    INVALID_CHUNKING_CONFIG = "invalid_chunking_config"
    GRAPH_ARTIFACTS_NOT_READY = "graph_artifacts_not_ready"
    ARTIFACT_STORAGE_FAILED = "artifact_storage_failed"
    ARTIFACT_SIZE_MISMATCH = "artifact_size_mismatch"
    DOCUMENT_CONTENT_MISSING = "document_content_missing"
    CONTENT_STORAGE_UNAVAILABLE = "content_storage_unavailable"
    ALL_DOCUMENTS_FAILED = "all_documents_failed"
    SPEND_LIMIT_REACHED = "spend_limit_reached"
    INDEXING_INTERRUPTED = "indexing_interrupted"
    UNEXPECTED_ERROR = "unexpected_error"


class IndexStatusEnum(StrEnum):
    NEW = "new"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    PARTIAL = "partial"
    OUTDATED = "outdated"


class EmbeddingPurpose(StrEnum):
    """What a text is embedded for: some models embed a document and a query differently."""

    DOCUMENT = "document"
    QUERY = "query"


class FileExtensionEnum(StrEnum):
    TXT = ".txt"
    MD = ".md"
    JSON = ".json"
    PDF = ".pdf"
    DOCX = ".docx"
    CSV = ".csv"
    HTML = ".html"


class SlotEnum(StrEnum):
    A = "a"
    B = "b"
