from typing import Any, ClassVar

from domain.enums import KnowledgeErrorCode

__all__ = [
    "ArtifactSizeMismatchError",
    "ArtifactStorageError",
    "ChunkingError",
    "ChunksNotIndexedError",
    "ContentStorageUnavailableError",
    "DocumentContentMissingError",
    "DocumentNotFoundError",
    "EmbedderRateLimitError",
    "EmbeddingConfigNotFoundError",
    "EmbeddingError",
    "EntityNotFoundError",
    "FileTextExtractingError",
    "GraphArtifactsNotReadyError",
    "GraphNotIndexedError",
    "GraphRagConfigNotFoundError",
    "IncompleteTableFilterError",
    "InvalidArtifactArchiveError",
    "InvalidChunkingConfigError",
    "KnowledgeError",
    "NoPreviewChunksProducedError",
    "NotRunningOperationError",
    "RagBeingIndexedError",
    "RagHasNoDocumentsError",
    "RagInProcessingError",
    "RagNotFoundError",
    "RelationshipNotFoundError",
    "RepositoryError",
    "SecretDecryptError",
    "UnsupportedError",
]


class KnowledgeError(Exception):
    """Base error for all domain errors.

    `code` says what failed. The keyword arguments an error is raised with (ids,
    component names, the rejected value) are kept in `fields`, and the message, written
    for the log, is `message_template` filled with them. What a user reads is chosen
    outside the domain from `code` and never from the message.

    `server_side` tells a failure of this service or its providers, logged as an
    error, from the caller's input or a resource state refusing the request, which a
    client error answer covers. An error is server-side unless it says otherwise.
    """

    code: ClassVar[KnowledgeErrorCode] = KnowledgeErrorCode.UNEXPECTED_ERROR
    message_template: ClassVar[str] = ""
    server_side: ClassVar[bool] = True

    def __init__(self, **fields: Any):
        self.fields = fields
        super().__init__(self.message_template.format(**fields))


class UnsupportedError(KnowledgeError):
    code = KnowledgeErrorCode.UNSUPPORTED
    server_side = False
    message_template = "Unsupported {that}: '{got}'"


class IncompleteTableFilterError(UnsupportedError):
    code = KnowledgeErrorCode.INCOMPLETE_TABLE_FILTER
    message_template = (
        "The graph table filter of RAG(id={rag_id}) needs a column and a value together, "
        "got column {filter_column!r}."
    )


class FileTextExtractingError(KnowledgeError):
    code = KnowledgeErrorCode.FILE_TEXT_EXTRACTION_FAILED
    message_template = "{extractor} failed to extract text from binary content."


class ChunkingError(KnowledgeError):
    code = KnowledgeErrorCode.CHUNKING_FAILED
    message_template = "{chunker} failed to chunk text."


class InvalidChunkingConfigError(KnowledgeError):
    code = KnowledgeErrorCode.INVALID_CHUNKING_CONFIG
    server_side = False
    message_template = "Invalid chunking config: {reason}."


class EmbeddingError(KnowledgeError):
    code = KnowledgeErrorCode.EMBEDDING_FAILED
    message_template = "{embedder} failed to embed text with {provider} model '{model}'."


class EmbedderRateLimitError(KnowledgeError):
    """The provider rate limited the embedding call past every retry, or asked for a longer wait."""

    code = KnowledgeErrorCode.EMBEDDER_RATE_LIMIT
    message_template = "{provider} model '{model}' was rate limited by the provider."


class SecretDecryptError(KnowledgeError):
    code = KnowledgeErrorCode.SECRET_DECRYPT_FAILED
    message_template = "Could not decrypt {field}: it is not a value sealed with the transport key."


class RepositoryError(KnowledgeError):
    code = KnowledgeErrorCode.REPOSITORY_FAILED
    message_template = "Repository call {function} failed."


class NoPreviewChunksProducedError(KnowledgeError):
    code = KnowledgeErrorCode.NO_CHUNKS_PRODUCED
    message_template = (
        "No preview chunks produced for Document(id={document_id}) of RAG(id={rag_id})."
    )


class EmbeddingConfigNotFoundError(KnowledgeError):
    code = KnowledgeErrorCode.EMBEDDING_CONFIG_NOT_FOUND
    server_side = False
    message_template = "Embedding config not found for RAG(id={rag_id})."


class DocumentNotFoundError(KnowledgeError):
    code = KnowledgeErrorCode.DOCUMENT_NOT_FOUND
    server_side = False
    message_template = "Document(id={document_id}) not found for RAG(id={rag_id})."


class RagHasNoDocumentsError(DocumentNotFoundError):
    code = KnowledgeErrorCode.RAG_HAS_NO_DOCUMENTS
    message_template = "RAG(id={rag_id}) has none of the requested documents."


class GraphRagConfigNotFoundError(KnowledgeError):
    code = KnowledgeErrorCode.GRAPH_RAG_CONFIG_NOT_FOUND
    server_side = False
    message_template = "Config not found for RAG(id={rag_id})."


class ChunksNotIndexedError(KnowledgeError):
    code = KnowledgeErrorCode.CHUNKS_NOT_INDEXED
    message_template = "Document(id={document_id}) chunks not indexed for RAG(id={rag_id})."


class GraphNotIndexedError(KnowledgeError):
    code = KnowledgeErrorCode.GRAPH_NOT_INDEXED
    server_side = False
    message_template = "Graph index output not available for RAG(id={rag_id}). Run indexing first."


class RagNotFoundError(KnowledgeError):
    code = KnowledgeErrorCode.RAG_NOT_FOUND
    server_side = False
    message_template = "RAG(id={rag_id}) not found."


class NotRunningOperationError(KnowledgeError):
    code = KnowledgeErrorCode.OPERATION_NOT_RUNNING
    server_side = False
    message_template = "No running {operation} for RAG(id={rag_id})."


class RagInProcessingError(KnowledgeError):
    code = KnowledgeErrorCode.RAG_IN_PROCESSING
    server_side = False
    message_template = "Cannot remove RAG(id={rag_id}) while it is being processed."


class RagBeingIndexedError(RagInProcessingError):
    code = KnowledgeErrorCode.RAG_BEING_INDEXED
    message_template = "Cannot export the artifacts of RAG(id={rag_id}) while it is being indexed."


class EntityNotFoundError(KnowledgeError):
    code = KnowledgeErrorCode.ENTITY_NOT_FOUND
    server_side = False
    message_template = "Entity(id={entity_id}) not found in RAG(id={rag_id}) graph index."


class RelationshipNotFoundError(KnowledgeError):
    code = KnowledgeErrorCode.RELATIONSHIP_NOT_FOUND
    server_side = False
    message_template = (
        "Relationship(id={relationship_id}) not found in RAG(id={rag_id}) graph index."
    )


class InvalidArtifactArchiveError(KnowledgeError):
    code = KnowledgeErrorCode.INVALID_ARTIFACT_ARCHIVE
    server_side = False
    message_template = "Invalid artifact archive: {reason}."


class GraphArtifactsNotReadyError(KnowledgeError):
    code = KnowledgeErrorCode.GRAPH_ARTIFACTS_NOT_READY
    server_side = False
    message_template = "Graph artifacts not ready for RAG(id={rag_id})."


class ArtifactStorageError(KnowledgeError):
    code = KnowledgeErrorCode.ARTIFACT_STORAGE_FAILED
    message_template = "Could not delete {failed_count} object(s) under '{prefix}'."


class ArtifactSizeMismatchError(ArtifactStorageError):
    code = KnowledgeErrorCode.ARTIFACT_SIZE_MISMATCH
    message_template = (
        "Object {key} size mismatch: expected {expected_size} bytes, wrote {written_size}."
    )


class DocumentContentMissingError(KnowledgeError):
    code = KnowledgeErrorCode.DOCUMENT_CONTENT_MISSING
    server_side = False
    message_template = "The content of {documents} is missing from storage."


class ContentStorageUnavailableError(KnowledgeError):
    code = KnowledgeErrorCode.CONTENT_STORAGE_UNAVAILABLE
    # Answered as a 503 the caller retries, with its own text, not as the fixed 500.
    server_side = False
    message_template = "Document storage could not be reached."
