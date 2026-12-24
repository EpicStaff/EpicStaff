from typing import TYPE_CHECKING

from utils.exceptions import CustomAPIExeption

from knowledge.constants import ALLOWED_FILE_TYPES

if TYPE_CHECKING:
    # Only a type here: the import service imports this module.
    from knowledge.services.storage_document_import_service import SkippedStorageFile


class UploadSourceCollectionSerializerValidationError(CustomAPIExeption):
    status_code = 400
    default_detail = "ValidationError occured in UploadSourceCollectionSerializer"


class DocumentUploadException(CustomAPIExeption):
    """Base exception for document upload errors.

    A 400 unless a subclass says otherwise: these describe what the client sent,
    so one that reaches the exception handler must not render as a server error.
    """

    status_code = 400
    default_detail = "The document upload was rejected."


class UploadRejectedException(DocumentUploadException):
    """Raised when files of an upload batch fail validation.

    The message lists every problem: per-file size and type errors, and what
    ``FileValidator`` rejected.
    """

    default_code = "upload_rejected"


class FileSizeExceededException(DocumentUploadException):
    """Raised when file size exceeds the allowed limit."""

    def __init__(self, file_name, max_size_mb):
        self.file_name = file_name
        self.max_size_mb = max_size_mb
        super().__init__(f"File '{file_name}' exceeds the maximum allowed size of {max_size_mb}MB")


class InvalidFileTypeException(DocumentUploadException):
    """Raised when file type is not allowed."""

    def __init__(self, file_name, file_extension):
        self.file_name = file_name
        self.file_extension = file_extension
        super().__init__(
            f"File '{file_name}' has invalid type '.{file_extension}'. "
            f"Allowed types: {', '.join(ALLOWED_FILE_TYPES)}"
        )


class CollectionNotFoundException(DocumentUploadException):
    """Raised when the source collection a URL addresses is not found."""

    status_code = 404
    default_code = "collection_not_found"

    def __init__(self, collection_id):
        self.collection_id = collection_id
        super().__init__(f"Source collection with id {collection_id} not found")


class NoFilesProvidedException(DocumentUploadException):
    """Raised when no files are provided for upload."""

    def __init__(self):
        super().__init__("No files provided for upload")


class DocumentNotFoundException(DocumentUploadException):
    """Raised when the document a URL addresses is not found."""

    status_code = 404
    default_code = "document_not_found"

    def __init__(self, document_id):
        self.document_id = document_id
        super().__init__(f"Document with id {document_id} not found")


class DocumentContentMissingException(CustomAPIExeption):
    """A document's content is gone from object storage although its database row remains.

    404 rather than 500: the row points at an object someone removed (a cleaned bucket, a
    database restored without its bucket), which no retry fixes.
    """

    status_code = 404
    default_detail = "The content of this document is missing from storage."
    default_code = "document_content_missing"


class DocumentNotEditableException(CustomAPIExeption):
    """The document's type or the new text cannot be saved as an edit."""

    status_code = 400
    default_code = "document_not_editable"


class DocumentIndexingInProgressException(CustomAPIExeption):
    """A document the edit would reach is being indexed."""

    status_code = 409
    default_code = "document_indexing_in_progress"

    def __init__(self, collection_names: list[str]):
        super().__init__(
            "The document is being indexed in these collections: "
            f"{', '.join(collection_names)}. Try again once indexing finishes."
        )


class EmbeddingIndexingInProgressException(CustomAPIExeption):
    """A change would give an embedder other vectors while a RAG is indexing with it."""

    status_code = 409
    default_code = "embedding_indexing_in_progress"

    def __init__(self, collection_names: list[str]):
        """
        Args:
            collection_names: The indexing collections of the caller's organization only.
                Empty when only another organization's RAG is indexing: the message then
                names none.
        """
        indexing = (
            f"These collections are indexing with this embedding model now: "
            f"{', '.join(collection_names)}."
            if collection_names
            else "A collection is indexing with this embedding model now."
        )
        super().__init__(
            f"{indexing} Stop indexing, or wait for it to finish, before you change the "
            "model or its dimensions."
        )
        self.context = {"collections": collection_names}


class InvalidCollectionIdException(DocumentUploadException):
    """Raised when collection_id parameter is invalid."""

    def __init__(self, collection_id_value):
        self.collection_id_value = collection_id_value
        super().__init__(
            f"Invalid collection_id: '{collection_id_value}'. Must be a valid integer."
        )


class StorageFilesNotFoundException(CustomAPIExeption):
    """Raised when a requested storage file is missing, in another org, or a system file.

    Deliberately carries no ids: naming the offending id would reveal which
    ids exist in other organizations.
    """

    status_code = 404
    default_detail = "Not found."
    default_code = "not_found"


class StorageImportLimitExceededException(DocumentUploadException):
    """Raised when a storage import selects more files or bytes than one upload allows."""

    default_code = "storage_import_limit_exceeded"


class NothingToImportException(DocumentUploadException):
    """Raised when every selected storage file was skipped.

    The error's `context` carries `skipped`: one `{storage_file_id, path, reason}`
    per file, the same items a successful import lists.
    """

    default_detail = "None of the selected storage files can be imported"
    default_code = "nothing_to_import"

    def __init__(self, skipped: list["SkippedStorageFile"]):
        super().__init__()
        self.skipped = skipped
        self.context = {"skipped": [item.to_dict() for item in skipped]}


class InvalidFieldType(CustomAPIExeption):
    """Raised when a field has invalid type"""

    status_code = 400

    def __init__(self, field_name, field_value, expected_type="integer"):
        self.field_name = field_name
        self.field_value = field_value
        self.expected_type = expected_type
        super().__init__(f"Invalid {field_name}: '{field_value}'. Must be a valid {expected_type}.")


class RagException(CustomAPIExeption):
    """Base exception for RAG operations."""

    status_code = 400
    default_detail = "RAG operation error"
    default_code = "rag_error"


class NaiveRagNotFoundException(RagException):
    """Raised when the NaiveRag a URL addresses is not found."""

    status_code = 404
    default_code = "naive_rag_not_found"

    def __init__(self, naive_rag_id):
        self.naive_rag_id = naive_rag_id
        super().__init__(f"NaiveRag with id {naive_rag_id} not found")


class DocumentConfigNotFoundException(RagException):
    """Raised when the document config a URL addresses is not found."""

    status_code = 404
    default_code = "document_config_not_found"

    def __init__(self, msg: str = "", config_id=None):
        if msg:
            super().__init__(msg)
        else:
            self.config_id = config_id
            super().__init__(f"Document config with id {config_id} not found")


class EmbedderNotFoundException(CustomAPIExeption):
    """Raised when the `embedder_id` a request body names is not found."""

    status_code = 400
    default_code = "embedder_not_found"

    def __init__(self, embedder_id):
        self.embedder_id = embedder_id
        super().__init__({"embedder_id": [f"Embedder with id {embedder_id} not found"]})


class InvalidChunkParametersException(CustomAPIExeption):
    """Raised when chunk parameters are invalid.

    `detail` is a message, or `{field: [message]}` when the fault lies in named fields.
    """

    status_code = 400
    default_code = "invalid_chunk_parameters"


class DocumentsNotFoundException(CustomAPIExeption):
    """Raised when some of the `document_ids` a request names are not found."""

    status_code = 400
    default_code = "documents_not_found"

    def __init__(self, document_ids):
        self.document_ids = document_ids
        super().__init__(
            {"document_ids": [f"Documents not found: {', '.join(map(str, document_ids))}"]}
        )


class NaiveRagAlreadyExistsException(RagException):
    """Raised when trying to create NaiveRag but it already exists."""

    def __init__(self, collection_id):
        self.collection_id = collection_id
        super().__init__(
            f"NaiveRag already exists for collection {collection_id}. Use update endpoint instead."
        )


class RagNotReadyForIndexingException(RagException):
    """Raised when RAG configuration is not ready for indexing."""

    def __init__(self, message: str):
        super().__init__(message)


class GraphRagNotFoundException(RagException):
    """Raised when the GraphRag a URL addresses is not found."""

    status_code = 404
    default_code = "graph_rag_not_found"

    def __init__(self, graph_rag_id):
        self.graph_rag_id = graph_rag_id
        super().__init__(f"GraphRag with id {graph_rag_id} not found")


class LLMConfigNotFoundException(CustomAPIExeption):
    """Raised when the `llm_id` a request body names is not found."""

    status_code = 400
    default_code = "llm_config_not_found"

    def __init__(self, llm_id):
        self.llm_id = llm_id
        super().__init__({"llm_id": [f"LLM config with id {llm_id} not found"]})


class InvalidGraphRagParametersException(RagException):
    """Raised when GraphRag parameters are invalid."""


class GraphRagDocumentNotFoundException(RagException):
    """Raised when the document a URL addresses is not linked to the GraphRag."""

    status_code = 404
    default_code = "graph_rag_document_not_found"

    def __init__(self, msg: str = "", document_id=None, graph_rag_id=None):
        if msg:
            super().__init__(msg)
        else:
            self.document_id = document_id
            self.graph_rag_id = graph_rag_id
            super().__init__(f"Document {document_id} is not linked to GraphRag {graph_rag_id}")


class RagCollectionMismatchException(RagException):
    """Raised when a RAG does not belong to the knowledge collection it is used with."""

    def __init__(self, rag_type, rag_id, collection_id):
        self.rag_type = rag_type
        self.rag_id = rag_id
        self.collection_id = collection_id
        super().__init__(
            f"{rag_type.capitalize()}Rag {rag_id} does not belong to "
            f"knowledge collection {collection_id}"
        )


class UnknownRagTypeException(RagException):
    """Raised when unknown RAG type is provided."""

    def __init__(self, rag_type):
        self.rag_type = rag_type
        super().__init__(f"Unknown RAG type: '{rag_type}'")


class KnowledgeNodeConfigurationError(RagException):
    """Raised when a KnowledgeNode is not runnable: missing source_collection/rag_type,
    or the rag_type has no built implementation to search."""

    status_code = 400
    default_code = "knowledge_node_misconfigured"


class RagIndexNotReadyException(RagException):
    """Base for a RAG that exists but whose index has not finished building."""

    status_code = 409
    default_code = "rag_index_not_ready"


class NoGraphRagForCollectionException(RagException):
    """Raised when a collection has no GraphRag configuration at all."""

    status_code = 404
    default_code = "graph_rag_not_found"

    def __init__(self, collection_id):
        self.collection_id = collection_id
        super().__init__(
            f"GraphRag for collection {collection_id} does not exist. "
            f"Create a GraphRag for this collection first."
        )


class GraphRagIndexNotReadyException(RagIndexNotReadyException):
    """Raised when GraphRag exists but its index has not finished building."""

    def __init__(self, collection_id):
        self.collection_id = collection_id
        super().__init__(
            f"GraphRAG index for collection {collection_id} not ready. "
            f"Run indexing and wait for rag_status='completed'."
        )


class GraphRagLlmNotConfiguredException(RagException):
    """Raised when GraphRag has no LLM config, e.g. after its LLM config was deleted."""

    status_code = 409
    default_code = "graph_rag_llm_not_configured"

    def __init__(self, collection_id):
        self.collection_id = collection_id
        super().__init__(f"GraphRag for collection {collection_id} has no LLM config.")


class GraphRagEmbedderNotConfiguredException(RagException):
    """Raised when GraphRag has no embedder config, e.g. after its embedder was deleted."""

    status_code = 409
    default_code = "graph_rag_embedder_not_configured"

    def __init__(self, collection_id):
        self.collection_id = collection_id
        super().__init__(f"GraphRag for collection {collection_id} has no embedder config.")


class GraphRagLlmAndEmbedderNotConfiguredException(RagException):
    """Raised when GraphRag has neither an LLM nor an embedder config."""

    status_code = 409
    default_code = "graph_rag_llm_and_embedder_not_configured"

    def __init__(self, collection_id):
        self.collection_id = collection_id
        super().__init__(
            f"GraphRag for collection {collection_id} has no LLM config and no embedder config."
        )


class GraphRagMetricsUnavailableException(RagException):
    """Raised when chunk metrics can't be fetched from the knowledge service."""

    status_code = 409

    def __init__(self, collection_id):
        self.collection_id = collection_id
        super().__init__(
            f"GraphRAG metrics for collection {collection_id} are temporarily "
            f"unavailable. Retry shortly."
        )


class NoNaiveRagForCollectionException(RagException):
    """Raised when a collection has no NaiveRag configuration at all."""

    status_code = 404
    default_code = "naive_rag_not_found"

    def __init__(self, collection_id):
        self.collection_id = collection_id
        super().__init__(
            f"NaiveRag for collection {collection_id} does not exist. "
            f"Create a NaiveRag for this collection first."
        )


class NaiveRagIndexNotReadyException(RagIndexNotReadyException):
    """Raised when NaiveRag exists but its index has not finished building."""

    def __init__(self, collection_id):
        self.collection_id = collection_id
        super().__init__(
            f"NaiveRAG index for collection {collection_id} not ready. "
            f"Run indexing and wait for rag_status='completed'."
        )
