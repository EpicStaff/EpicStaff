"""The text users read for a knowledge error, chosen by its code.

Both the REST error handlers and the text stored on a failed RAG or document (which
django_app serves to the browser) read it from here, so it belongs to neither adapter
layer and depends on the domain only. A template may name only the fields that
describe the caller's own input (`that`, `got`, `field`, `operation`, `reason`),
never an id: ids go to the log with the error.
"""

from collections.abc import Mapping
from typing import Any

from domain.enums import KnowledgeErrorCode
from domain.models import IndexingFailure

__all__ = [
    "INDEXING_SERVER_ERROR_MESSAGE",
    "SERVER_SIDE_CODES",
    "USER_MESSAGE_TEMPLATES",
    "indexing_failure_message",
    "user_message",
]

INDEXING_SERVER_ERROR_MESSAGE = "Indexing failed because of a server error."

# Failures of this service itself, not of the caller's input: users get a fixed fact.
SERVER_SIDE_CODES = frozenset(
    {
        KnowledgeErrorCode.REPOSITORY_FAILED,
        KnowledgeErrorCode.ARTIFACT_STORAGE_FAILED,
        KnowledgeErrorCode.ARTIFACT_SIZE_MISMATCH,
        KnowledgeErrorCode.UNEXPECTED_ERROR,
    }
)

USER_MESSAGE_TEMPLATES: Mapping[KnowledgeErrorCode, str] = {
    KnowledgeErrorCode.UNSUPPORTED: "The {that} '{got}' isn't supported.",
    KnowledgeErrorCode.INCOMPLETE_TABLE_FILTER: (
        "The filter column and the filter value must be set together."
    ),
    KnowledgeErrorCode.FILE_TEXT_EXTRACTION_FAILED: "The text couldn't be extracted from the file.",
    KnowledgeErrorCode.CHUNKING_FAILED: "The text couldn't be split into chunks.",
    KnowledgeErrorCode.EMBEDDING_FAILED: "The text couldn't be embedded.",
    KnowledgeErrorCode.EMBEDDER_RATE_LIMIT: (
        "The embedding provider's rate limit was reached. Try again later."
    ),
    KnowledgeErrorCode.SECRET_DECRYPT_FAILED: "The {field} couldn't be decrypted.",
    KnowledgeErrorCode.NO_CHUNKS_PRODUCED: "The document produced no chunks.",
    KnowledgeErrorCode.EMBEDDING_CONFIG_NOT_FOUND: (
        "The knowledge source has no embedding settings."
    ),
    KnowledgeErrorCode.DOCUMENT_NOT_FOUND: "The document wasn't found.",
    KnowledgeErrorCode.RAG_HAS_NO_DOCUMENTS: "The knowledge source has no documents.",
    KnowledgeErrorCode.GRAPH_RAG_CONFIG_NOT_FOUND: "The knowledge source has no graph settings.",
    KnowledgeErrorCode.CHUNKS_NOT_INDEXED: "The document's chunks weren't indexed.",
    KnowledgeErrorCode.GRAPH_NOT_INDEXED: "The graph isn't indexed yet.",
    KnowledgeErrorCode.RAG_NOT_FOUND: "The knowledge source wasn't found.",
    KnowledgeErrorCode.OPERATION_NOT_RUNNING: "No {operation} is running for this knowledge source.",
    KnowledgeErrorCode.RAG_IN_PROCESSING: (
        "The knowledge source can't be removed while it's being processed."
    ),
    KnowledgeErrorCode.RAG_BEING_INDEXED: "The knowledge source is being indexed.",
    KnowledgeErrorCode.ENTITY_NOT_FOUND: "The entity wasn't found in the graph.",
    KnowledgeErrorCode.RELATIONSHIP_NOT_FOUND: "The relationship wasn't found in the graph.",
    KnowledgeErrorCode.INVALID_ARTIFACT_ARCHIVE: "The archive isn't valid: {reason}.",
    KnowledgeErrorCode.INVALID_CHUNKING_CONFIG: "The chunking settings aren't valid: {reason}.",
    KnowledgeErrorCode.GRAPH_ARTIFACTS_NOT_READY: "The graph files aren't ready yet.",
    KnowledgeErrorCode.ALL_DOCUMENTS_FAILED: "Failed to index all documents.",
    # The limit, the spend and the reset stay out: the text is stored, so it would go stale.
    KnowledgeErrorCode.SPEND_LIMIT_REACHED: "Spend limit reached",
    KnowledgeErrorCode.INDEXING_INTERRUPTED: (
        "Indexing was interrupted by a service restart. Start it again."
    ),
    # The error names the document or its storage key for the log; the user text names neither.
    KnowledgeErrorCode.DOCUMENT_CONTENT_MISSING: "The document's file is missing from storage.",
    KnowledgeErrorCode.CONTENT_STORAGE_UNAVAILABLE: (
        "Document storage couldn't be reached. Try again shortly."
    ),
}


def user_message(code: KnowledgeErrorCode, fields: Mapping[str, Any]) -> str:
    """Return the text a user reads for a client-side failure `code`."""
    return USER_MESSAGE_TEMPLATES[code].format_map(fields)


def indexing_failure_message(failure: IndexingFailure) -> str:
    """Return the text stored on a failed RAG or document for `failure`."""
    if failure.code in SERVER_SIDE_CODES:
        return INDEXING_SERVER_ERROR_MESSAGE
    return user_message(failure.code, failure.fields)
