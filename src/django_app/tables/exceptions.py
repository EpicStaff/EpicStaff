import math
from typing import TYPE_CHECKING

from rest_framework.exceptions import Throttled, ValidationError
from utils.exceptions import CustomAPIExeption

from tables.constants.knowledge_constants import (
    ALLOWED_FILE_TYPES,
)
from tables.import_export.enums import EntityType

if TYPE_CHECKING:
    # Only a type here: the import service imports this module.
    from tables.services.knowledge_services.storage_document_import_service import (
        SkippedStorageFile,
    )

__all__ = ["CustomAPIExeption"]


def _in_flow(sentence: str, flow_name: str | None) -> str:
    """End a Run error sentence, naming the subflow it is about.

    `flow_name` is None for the flow the user ran: that one needs no naming.
    """
    if flow_name is None:
        return f"{sentence}."
    return f'{sentence} in flow "{flow_name}".'


class GraphEntryPointException(CustomAPIExeption):
    status_code = 400
    default_detail = "No node connected to start node"


class SubflowEntryPointException(GraphEntryPointException):
    """Raised on run when a flow a Subflow node uses has no node connected to its Start.

    Names that flow and the Subflow node that uses it, since the flow the user ran
    may well be fine.
    """

    default_code = "subflow_entry_point_missing"

    def __init__(self, *, flow_name: str, subflow_node_label: str):
        super().__init__(
            detail=(
                f'No node connected to start node in flow "{flow_name}" '
                f'(used by Subflow node "{subflow_node_label}").'
            )
        )


class GraphNotFoundError(CustomAPIExeption):
    """Raised for a graph id that is missing or owned by an org the caller is not in."""

    status_code = 404
    default_detail = "Provided graph does not exist"
    default_code = "graph_not_found"


class SessionNotFoundError(CustomAPIExeption):
    """Raised for a session id that is missing or owned by an org the caller is not in."""

    status_code = 404
    default_detail = "Session not found."
    default_code = "session_not_found"


class ParentSessionNotFoundError(CustomAPIExeption):
    """Raised for a parent_session_id that is missing or owned by a different org than the graph being run.

    400, not 404: the id is a reference inside the request body, not the resource being addressed.
    """

    status_code = 400
    default_detail = "Parent session not found."
    default_code = "parent_session_not_found"


class TriggerNodesRequireUsePermissionError(CustomAPIExeption):
    """Raised when a caller without USE on flows would create or edit a trigger node.

    Trigger nodes (webhook, Telegram, schedule) start flow runs by themselves, so
    writing one is gated on the same permission as running the flow.
    """

    status_code = 403
    default_detail = (
        "Trigger nodes (webhook, Telegram, schedule) start flow runs, so creating or "
        "editing them requires the Use permission on flows."
    )
    default_code = "trigger_nodes_require_use_permission"


class FlowWithTriggerNodesRequiresUsePermissionError(CustomAPIExeption):
    """Raised when a caller without USE on flows would copy, import or restore trigger nodes.

    Distinct from TriggerNodesRequireUsePermissionError (editing one trigger node) so a
    client can tell a refused copy/import/restore from a refused edit.
    """

    status_code = 403
    default_detail = (
        "This flow contains trigger nodes (webhook, Telegram, schedule). Copying, "
        "importing or restoring it requires the Use permission on flows."
    )
    default_code = "flow_with_trigger_nodes_requires_use_permission"


class BuiltInToolCopyRequiresVenvCreateError(CustomAPIExeption):
    """Raised when a caller who may not create venvs would copy a built-in tool with libraries.

    The copy is a custom tool, so it no longer runs in the built-in tools' venv: copying
    creates a venv with the tool's libraries in the caller's organization.
    """

    status_code = 403
    default_detail = (
        "Copying this built-in tool creates a venv for its libraries, which requires the "
        "Create permission on venvs."
    )
    default_code = "built_in_tool_copy_requires_venv_create_permission"


class CodeWithSecretsRequiresSecretsUsePermissionError(CustomAPIExeption):
    """Raised when a caller without USE on secrets would copy or restore code that reads secrets.

    Covers copying a flow or tool, restoring a flow version or creating a flow from
    one, and restoring a recycle-bin item that brings such code back: the result is the
    caller's own code, which reads the secrets for them. The message names no action,
    as the bulk recycle-bin restore shows it verbatim. Editing such code is a 400 field
    error of the save instead, so a client can tell the two apart.
    """

    status_code = 403
    default_detail = (
        "This contains code that reads secrets. This action requires the Use permission on secrets."
    )
    default_code = "code_with_secrets_requires_secrets_use_permission"


class CodeRunTargetNotFoundError(Exception):
    """Raised for a test-run target that is missing, deleted, owned by another org,
    or whose code slot is empty. The caller maps it to the same error as a missing
    id, so none of these cases is distinguishable from outside."""

    def __init__(self, target_id: int):
        super().__init__(f"Code run target {target_id} does not exist.")
        self.target_id = target_id


class UploadSourceCollectionSerializerValidationError(CustomAPIExeption):
    status_code = 400
    default_detail = "ValidationError occured in UploadSourceCollectionSerializer"


class TaskSerializerError(CustomAPIExeption):
    status_code = 400
    default_detail = "SerializerError occured during Task serialization"


class AgentSerializerError(CustomAPIExeption):
    status_code = 400
    default_detail = "SerializerError occurred during Agent serialization"


class EndNodeValidationError(CustomAPIExeption):
    status_code = 400
    default_detail = "The End node's Output Map is broken."

    @classmethod
    def broken_output_map(cls, *, flow_name: str | None) -> "EndNodeValidationError":
        return cls(_in_flow("The End node's Output Map is broken", flow_name))

    @classmethod
    def outputs_not_variables(
        cls, *, keys: list[str], flow_name: str | None
    ) -> "EndNodeValidationError":
        return cls(
            " ".join(
                _in_flow(f'Output "{key}" of the End node isn\'t a flow variable', flow_name)
                for key in keys
            )
        )


class FileNodeValidationError(CustomAPIExeption):
    """Raised on run for a File Extractor or Audio to text node with nothing mapped to its input."""

    status_code = 400

    def __init__(self, *, node_kind: str, node_label: str, flow_name: str | None):
        super().__init__(
            detail=_in_flow(f'{node_kind} node "{node_label}" has no input file', flow_name)
        )


class KnowledgeNodeRunValidationError(CustomAPIExeption):
    status_code = 400

    def __init__(self, *, node_labels: list[str], flow_name: str | None):
        super().__init__(
            detail=" ".join(
                _in_flow(
                    f'Knowledge Retriever node "{node_label}" has no collection, RAG or query',
                    flow_name,
                )
                for node_label in node_labels
            )
        )


class HumanApprovalNodeRunValidationError(CustomAPIExeption):
    """Raised on run for Human approval nodes that nobody could decide."""

    status_code = 400

    def __init__(self, *, node_labels: list[str], flow_name: str | None):
        super().__init__(
            detail=" ".join(
                _in_flow(f'Human approval node "{node_label}" has no active approvers', flow_name)
                for node_label in node_labels
            )
        )


class InvalidTaskOrderError(CustomAPIExeption):
    status_code = 409
    default_detail = "A task cannot be placed before its context dependency. Please reorder the tasks or delete context."
    default_code = "invalid_context_task_order"


class ContentHashConflictError(CustomAPIExeption):
    status_code = 409
    default_detail = "Node has been modified by another user. Please refresh and try again."
    default_code = "content_hash_conflict"


class GraphSaveVersionConflictError(CustomAPIExeption):
    status_code = 409
    default_detail = "Graph has been modified by another user. Please refresh and try again."
    default_code = "graph_version_conflict"

    def __init__(self, current_version: int | None):
        super().__init__(detail=self.default_detail, code=self.default_code)
        self.current_version = current_version
        self.context = {"current_version": current_version}


class SubGraphValidationError(CustomAPIExeption):
    """Raised on run for a Subflow node that can't run: no flow selected, or a loop of flows."""

    status_code = 400
    default_detail = "A Subflow node can't run."

    @classmethod
    def no_flow_selected(
        cls, *, node_label: str, flow_name: str | None
    ) -> "SubGraphValidationError":
        return cls(_in_flow(f'Subflow node "{node_label}" has no flow selected', flow_name))

    @classmethod
    def runs_own_flow(cls, *, node_label: str, flow_name: str | None) -> "SubGraphValidationError":
        return cls(_in_flow(f'Subflow node "{node_label}" runs its own flow', flow_name))

    @classmethod
    def loop_through_run_flow(cls, *, node_label: str, flow_name: str) -> "SubGraphValidationError":
        """The loop comes back to the flow the user ran; `flow_name` is the flow the node runs."""
        return cls(f'Subflow node "{node_label}" makes a loop through flow "{flow_name}".')

    @classmethod
    def leads_to_loop(cls, *, node_label: str, flow_name: str) -> "SubGraphValidationError":
        """The loop is among subflows only; `flow_name` is the first flow on it."""
        return cls(f'Subflow node "{node_label}" leads to a loop in flow "{flow_name}".')


class ExportCycleError(CustomAPIExeption):
    """A cycle was detected among the entities being exported."""

    status_code = 400
    default_code = "export_cycle_detected"

    def __init__(self, cycle_path: list[tuple[str, int]]):
        self.cycle_path = cycle_path
        cycle_str = " → ".join(
            f"{entity_type}({entity_id})" for entity_type, entity_id in cycle_path
        )
        super().__init__(
            detail=f"Cycle detected in export dependencies: {cycle_str}", code=self.default_code
        )


class BuiltInToolModificationError(CustomAPIExeption):
    """
    Exception raised when someone tries to modify a built-in PythonCodeTool.
    """

    def __init__(self, detail="Unable to remove built-in tools", code=None):
        super().__init__(detail=detail, code=code, status_code=400)


class UnknownToolLabelError(CustomAPIExeption):
    """A tool list filter names a label that is not a tool label of the active org or a built-in one.

    Another organization's label gets this same 400, so the answer does not reveal that it exists.
    """

    status_code = 400
    default_code = "unknown_tool_label"

    def __init__(self):
        # Keyed by the query parameter, so the error item's `attr` names it.
        super().__init__(detail={"labels": ["Unknown tool label."]})


class NotInRecycleBinError(CustomAPIExeption):
    """The row isn't in the recycle bin (it's live, or was binned before batches existed)."""

    status_code = 404
    # The exception handler renders the class's default_code, not a per-instance code.
    default_code = "not_in_recycle_bin"
    default_detail = "Not found in the recycle bin."


class RestoreConflictError(CustomAPIExeption):
    """A restore picked a free name or number, and something else took it before the restore committed."""

    status_code = 409
    default_code = "restore_conflict"
    default_detail = "Something else just took this item's name. Try the restore again."


class CrossOrgCascadeError(CustomAPIExeption):
    """A delete would change a row of another organization than the one it started in.

    409, not 500: the request is valid and the caller did nothing wrong; the data
    holds a link no API path creates, and the delete can't go ahead while it's there.
    The message names neither the row nor its organization, so it can't be used to
    learn what another organization holds; the server log has the details.
    """

    status_code = 409
    default_code = "cross_org_cascade"
    default_detail = (
        "This item is linked to data it can't be deleted with. Nothing was deleted. "
        "Contact an administrator."
    )


class StorageRestoreConflictError(CustomAPIExeption):
    """An object nobody indexed already sits where a restored storage item would go."""

    status_code = 409
    default_code = "storage_restore_conflict"

    def __init__(self, path: str):
        super().__init__(
            detail=f"Can't restore to '{path}': storage already holds a file there that isn't listed. "
            "Ask an administrator to re-index storage, then try again."
        )


class RegisterTelegramTriggerError(CustomAPIExeption):
    status_code = 400
    default_detail = "Error occurred while registering Telegram trigger"
    # Telegram's HTTP status when `setWebhook` itself failed with one; a safe int.
    telegram_http_status: int | None = None


class TelegramRegistrationPreconditionError(RegisterTelegramTriggerError):
    """Raised when a node's configuration makes registration impossible.

    Its detail is always a fixed or validator message, never a secret value,
    so it is safe to log -- unlike other `RegisterTelegramTriggerError`s.
    """


class TelegramBotKeyNotConfiguredError(CustomAPIExeption):
    status_code = 400
    default_detail = "This Telegram trigger node has no bot key configured."
    default_code = "telegram_bot_key_not_configured"


class TelegramWebhookInfoUnavailableError(CustomAPIExeption):
    """Raised when Telegram's getWebhookInfo cannot be read.

    The detail is fixed on purpose: the underlying `requests` error message
    contains the request URL, which embeds the bot token.
    """

    status_code = 502
    default_detail = "Could not fetch webhook info from Telegram."
    default_code = "telegram_webhook_info_unavailable"


class TelegramBotKeyRejectedError(CustomAPIExeption):
    """Raised when Telegram answers 401 or 404 for a node's bot key.

    The detail is fixed on purpose: the underlying error text embeds the bot token.
    """

    status_code = 422
    default_detail = (
        "Telegram rejected this bot key. Check the secret selected as the bot key on this node."
    )
    default_code = "telegram_bot_key_rejected"


class TelegramApiError(Exception):
    """A Telegram Bot API call failed.

    The message is built from safe facts only (failure kind, HTTP status,
    Telegram's numeric `error_code`) and never from the underlying exception
    text: the request URL embeds the bot token and the webhook `secret_token`.
    `http_status` is Telegram's HTTP status when the failure had one.
    """

    def __init__(self, message: str, http_status: int | None = None):
        super().__init__(message)
        self.http_status = http_status


class TelegramRegistrationBlockedError(CustomAPIExeption):
    """Raised when a node's configuration makes registering its webhook impossible.

    The error's `context` carries `registration_blocker: {code, message}`, the same
    object the webhook-info endpoint reports.
    """

    status_code = 409
    default_detail = "This node's configuration does not allow registering its webhook."
    default_code = "telegram_registration_blocked"

    def __init__(self, blocker_code: str, blocker_message: str):
        super().__init__()
        self.context = {"registration_blocker": {"code": blocker_code, "message": blocker_message}}


class TelegramRegistrationFailedError(CustomAPIExeption):
    """Raised when an explicit webhook registration fails.

    The detail is fixed on purpose: the underlying error can carry the bot token.
    """

    status_code = 502
    default_detail = (
        "Telegram could not register the webhook. Check the panel status and try again."
    )
    default_code = "telegram_registration_failed"


class PythonCodeToolConfigSerializerError(CustomAPIExeption):
    """
    Exception raised when someone tries to modify a built-in PythonCodeToolConfig.
    """

    def __init__(
        self,
        detail="ValidationError occured in PythonCodeToolConfigSerializer",
        code=None,
    ):
        super().__init__(detail=detail, code=code, status_code=400)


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


class ScheduleTriggerValidationError(CustomAPIExeption):
    status_code = 400
    default_detail = "ValidationError occurred in ScheduleTriggerValidator"
    default_code = "schedule_trigger_validation_error"


class BulkSaveValidationError(ValidationError):
    """A flow save that failed validation; nothing of it was written.

    `detail` nests every problem under the part of the payload it is in, a node by its
    list and position: `{"llm_node_list": {"3": {"prompt_configs": ...}}}`.
    """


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


class QuickstartRefusedError(CustomAPIExeption):
    """Quickstart refused the request for a reason the caller can fix; the text says which."""

    status_code = 400
    default_code = "quickstart_refused"


class QuickstartConflictError(CustomAPIExeption):
    """Other requests kept changing quickstart's model; nothing was created and a new try may succeed."""

    status_code = 409
    default_code = "quickstart_conflict"


class QuickstartFailedError(CustomAPIExeption):
    """Quickstart failed unexpectedly; the text is the generic one, the cause is in the log."""

    status_code = 500
    default_code = "quickstart_failed"


class QuickstartNotFoundError(CustomAPIExeption):
    """The organization has no quickstart configuration to apply yet."""

    status_code = 404
    default_detail = "No quickstart config found. Run POST /quickstart/ first."
    default_code = "quickstart_not_found"


class LLMConfigMissingError(CustomAPIExeption):
    """Raised when the Flow Assistant has no LLM config and its org has no Flow Assistant default."""

    status_code = 400
    default_detail = (
        "No LLM is set for the Flow Assistant. Choose one in the assistant settings, "
        "or set the Flow Assistant default in Settings → AI Models."
    )
    default_code = "flow_assistant_llm_config_missing"


class LLMConfigInvalidError(CustomAPIExeption):
    """Raised when the llm_config can't be loaded into a usable client."""

    status_code = 400
    default_detail = "LLM configuration is invalid."
    default_code = "flow_assistant_llm_config_invalid"


class ConfigProviderMissingError(CustomAPIExeption):
    """Raised when an LLM or embedding config reaches a session without a usable provider.

    The provider foreign keys are SET_NULL, so deleting a provider leaves the configs
    that used it pointing at nothing. One class for both kinds: only the label in the
    message differs.
    """

    status_code = 400
    default_detail = "The config has no model or provider."
    default_code = "config_provider_missing"

    def __init__(self, config_kind: str, config_name: str):
        self.config_kind = config_kind
        self.config_name = config_name
        super().__init__(
            f"{config_kind} config '{config_name}' has no model or provider (it may have been deleted). "
            "Choose a model with a provider and try again.",
            code=self.default_code,
        )


class ConfigNeedsReviewError(CustomAPIExeption):
    """Raised when a run would use a config that needs review before it can work.

    A catalog update can lower a model's limit, drop a choice or drop a setting under an
    LLM or embedding config that stored it. The run refuses instead of sending something
    other than what the user set. A decision model config that lacks something it needs (a
    model, a key, a base URL) refuses too, with its own `summary`.
    """

    status_code = 400
    default_detail = "The config's settings need review before it can run."
    default_code = "config_needs_review"

    def __init__(
        self,
        config_kind: str,
        config_name: str,
        problems: list[str],
        *,
        summary: str = "has settings its model does not accept",
    ):
        self.config_kind = config_kind
        self.config_name = config_name
        self.problems = problems
        super().__init__(
            f"{config_kind} config '{config_name}' {summary}: "
            # A problem line may end with its own period.
            f"{'; '.join(problem.rstrip('.') for problem in problems)}. "
            "Edit the config in Settings → AI Models and try again.",
            code=self.default_code,
        )


class ModelNotAllowedError(CustomAPIExeption):
    """Raised when a run would use a config whose model the organization's policy does not allow.

    One class for every kind: only the label in the message differs. `reason` is the
    policy's own text (the model is not on the lists, custom models are off, or decision models
    may not use an LLM config).
    """

    status_code = 400
    default_detail = "The config's model is not allowed in this organization."
    default_code = "model_not_allowed"

    def __init__(self, config_kind: str, config_name: str, model_name: str, reason: str):
        self.config_kind = config_kind
        self.config_name = config_name
        self.model_name = model_name
        self.reason = reason
        super().__init__(
            f"{config_kind} config '{config_name}' uses model '{model_name}'. {reason} "
            "Choose another model in Settings → AI Models and try again.",
            code=self.default_code,
        )


class ConfigValidationError(CustomAPIExeption):
    """Raised when a model config's `parameters` or `connection` break the model catalog.

    `detail` is `{"parameters": {name: [message]}, "connection": {name: [message]}}`, a
    part's value a plain list when the part is not an object, so each error item names
    its field by its dotted path (`parameters.temperature`) for the client to mark it.
    No message quotes the value of a secret connection field.
    """

    status_code = 400
    default_detail = "The config's settings are not valid for its model."
    default_code = "invalid"


class ToolExecutionError(CustomAPIExeption):
    """Raised when a tool callable raises during execution."""

    status_code = 500
    default_detail = "Tool execution failed."
    default_code = "flow_assistant_tool_execution_failed"


class NodeChildValidationError(CustomAPIExeption):
    """Base for a node's nested child row that is invalid but can only be detected
    while the node's children are written.

    Graph bulk save reports a subclass under the failing item's list key and index,
    like any other item error; the single-node API returns it as a plain 400.
    """

    status_code = 400


class PromptNotFoundError(NodeChildValidationError):
    """Raised when a prompt reference in a condition group doesn't resolve to one of THIS node's prompts."""

    default_code = "prompt_not_found"

    def __init__(self, value: int | str):
        self.value = value
        super().__init__(
            f"Prompt {value} doesn't exist or belong to another organization.",
            code=self.default_code,
        )


class SectionIdConflictError(NodeChildValidationError):
    """Raised when a section id in the payload already belongs to a different CDT node."""

    default_code = "section_id_conflict"

    def __init__(self, value: str):
        self.value = value
        super().__init__(
            f"Section {value} already belongs to another node.",
            code=self.default_code,
        )


class SectionNotFoundError(NodeChildValidationError):
    """Raised when a condition group references a section id not present among this node's sections."""

    default_code = "section_not_found"

    def __init__(self, value: str):
        self.value = value
        super().__init__(
            f"Section {value} doesn't exist on this node.",
            code=self.default_code,
        )


class ClassificationDecisionTableNodeNotFoundError(CustomAPIExeption):
    """Raised when a CDT node id doesn't resolve within the caller's org (cross-org and nonexistent ids are indistinguishable)."""

    status_code = 404
    default_code = "classification_decision_table_node_not_found"

    def __init__(self, pk):
        self.pk = pk
        super().__init__(
            f"Classification decision table node {pk} not found.",
            code=self.default_code,
        )


class CdtExplainLLMConfigNotFoundError(CustomAPIExeption):
    """Raised when the explain endpoint's llm_config doesn't resolve within the caller's org, or can't build a client."""

    status_code = 404
    default_code = "cdt_explain_llm_config_not_found"

    def __init__(self, llm_config_id):
        self.llm_config_id = llm_config_id
        super().__init__(
            f"LLM config {llm_config_id} doesn't exist, belongs to another organization, "
            "or has no usable model.",
            code=self.default_code,
        )


class CdtExplainLLMConfigInvalidError(CustomAPIExeption):
    """Raised when the explain endpoint's llm_config holds a value no client can send."""

    status_code = 400
    default_code = "cdt_explain_llm_config_invalid"


class CdtExplainUpstreamError(CustomAPIExeption):
    """Raised when every batch of the explain request failed upstream."""

    status_code = 502
    default_detail = "The explanation could not be generated. Please try again."
    default_code = "cdt_explain_upstream_failed"


class CdtExplainTimedOutError(CustomAPIExeption):
    """Raised when every batch of the explain request was cut off by the request deadline."""

    status_code = 504
    default_detail = (
        "The model did not answer in time. Explain fewer steps or choose a faster model."
    )
    default_code = "cdt_explain_timed_out"


class InUseRestrictedError(CustomAPIExeption):
    """Raised by the single-object destroy path when the entity is referenced
    from something the caller cannot see (BaseDeleteService.assert_deletable).
    A fixed business rule on the row, not a change in the caller's own
    permissions, so it carries its own code: the frontend must not treat it
    as stale permissions."""

    status_code = 403
    default_detail = "This item is used somewhere you don't have access to, so it can't be deleted."
    default_code = "in_use_restricted"


class CdtExplainLLMConfigMissingKeyError(CustomAPIExeption):
    """Raised instead of `CdtExplainUpstreamError` when the LLM config has no API key.

    Decided after the calls, not before: keyless providers (Ollama, vLLM) are
    legitimate, and nothing knows reliably which providers need a key — litellm
    even reports a missing key as a different exception class per provider.
    """

    status_code = 422
    default_code = "cdt_explain_llm_config_missing_key"

    def __init__(self, llm_config_id):
        self.llm_config_id = llm_config_id
        super().__init__(
            f"LLM config {llm_config_id} has no API key, and no explanation could be "
            "generated with it. Add an API key to the config, or choose another one.",
            code=self.default_code,
        )


class StorageQuotaExceeded(CustomAPIExeption):
    status_code = 413
    default_detail = "Storage quota exceeded for this organization."
    default_code = "storage_quota_exceeded"


class UploadTooLarge(CustomAPIExeption):
    status_code = 413
    default_detail = "Uploaded file is too large."
    default_code = "upload_too_large"


class StoragePathIsFile(CustomAPIExeption):
    """A folder is needed where a file of that name, or of a parent folder, exists."""

    status_code = 409
    default_code = "storage_path_is_file"

    def __init__(self, path: str):
        super().__init__(
            f"{path!r} cannot be a folder: a file exists at that path or at one of its parents."
        )


class StoragePathExists(CustomAPIExeption):
    """A folder was asked to be created where a file or folder already exists."""

    status_code = 409
    default_code = "storage_path_exists"

    def __init__(self, path: str):
        super().__init__(f"Path already exists: {path}")


class OverwriteNotPermitted(CustomAPIExeption):
    """Replacing an existing file needs FILES:UPDATE on top of FILES:CREATE."""

    status_code = 403
    default_detail = "Replacing an existing file requires permission to edit files."
    default_code = "overwrite_not_permitted"


class RangeNotSatisfiable(CustomAPIExeption):
    status_code = 416
    default_detail = "Requested range starts past the end of the file."
    default_code = "range_not_satisfiable"

    def __init__(self, file_size: int | None = None):
        super().__init__()
        # RFC 9110: a 416 names the current length, so the client can retry within it.
        self.headers = {"Content-Range": f"bytes */{file_size}"} if file_size is not None else {}


class UploadSlotsBusy(CustomAPIExeption):
    """No upload slot of this worker freed up in time."""

    status_code = 503
    default_detail = "The server is busy with other uploads. Please retry shortly."
    default_code = "upload_slots_busy"

    def __init__(self, retry_after: float):
        super().__init__()
        self.headers = {"Retry-After": str(math.ceil(retry_after))}


class OrgUploadLimitReached(Throttled):
    """The organization already runs its share of uploads; a Throttled, so it renders as 429."""

    default_detail = "Your organization already has the maximum number of uploads in progress."
    default_code = "org_upload_limit_reached"


class UploadIdleTimeout(CustomAPIExeption):
    status_code = 408
    default_code = "upload_idle_timeout"

    def __init__(self, idle_seconds: float):
        super().__init__(
            f"No data arrived for {math.ceil(idle_seconds)} seconds; the upload was aborted."
        )


class UploadDurationExceeded(CustomAPIExeption):
    status_code = 408
    default_code = "upload_duration_exceeded"

    def __init__(self, max_seconds: float):
        super().__init__(
            f"The upload did not finish within the allowed {math.ceil(max_seconds)} seconds "
            "and was aborted."
        )


class StorageUnavailable(CustomAPIExeption):
    """Object storage could not be reached or answered with a server error."""

    status_code = 503
    default_detail = "File storage is temporarily unavailable. Please retry later."
    default_code = "storage_unavailable"
    # Long enough for a storage server restart, short enough not to strand a user.
    RETRY_AFTER_SECONDS = 30

    def __init__(self):
        super().__init__()
        self.headers = {"Retry-After": str(self.RETRY_AFTER_SECONDS)}


class OrganizationStoragePurgeError(CustomAPIExeption):
    """An organization delete was refused because its stored files could not all be deleted."""

    status_code = 503
    default_detail = (
        "The organization's files could not be deleted from storage, so the organization "
        "was not deleted. Please retry later."
    )
    default_code = "organization_storage_not_purged"


class KeyValueEntryKeyInvalidError(CustomAPIExeption):
    status_code = 400
    default_code = "key_value_entry_key_invalid"

    def __init__(self, key: str, reason: str):
        shown = key if len(key) <= 100 else f"{key[:100]}…"
        super().__init__(f"Key {shown!r} is not a valid key: {reason}.", code=self.default_code)


class KeyValueEntryValueTooLargeError(CustomAPIExeption):
    status_code = 400
    default_code = "key_value_entry_value_too_large"

    def __init__(self, size_bytes: int, max_bytes: int):
        super().__init__(
            f"Value is {size_bytes} bytes; the limit is {max_bytes} bytes.", code=self.default_code
        )


class KeyValueModeDeniedError(CustomAPIExeption):
    """Raised when the caller lacks the key_value_tables permissions a node's mode needs.

    Its own code keeps the frontend from treating this business-rule 403 as a
    changed-permissions 403, which reloads the app.
    """

    status_code = 403
    default_code = "key_value_mode_denied"
    _PERMISSION_LABELS = {"read": "View", "write": "Create and Edit", "delete": "View and Delete"}

    def __init__(self, mode: str, table_name: str):
        super().__init__(
            f"You need Key-Value Tables {self._PERMISSION_LABELS[mode]} permission to configure "
            f"a {mode} node on the table '{table_name}'.",
            code=self.default_code,
        )


class KeyValueSessionNotActiveError(CustomAPIExeption):
    status_code = 409
    default_code = "key_value_session_not_active"

    # The text reaches the Key-Value node's card in the session, so it names no id; the
    # request's URL, which carries the ids, is in the log.
    default_detail = "The session isn't running."


class KeyValueTableNotFoundError(CustomAPIExeption):
    status_code = 404
    default_code = "key_value_table_not_found"

    default_detail = "The key-value table wasn't found."


class InvalidTestRunPayloadError(CustomAPIExeption):
    """A test-run payload does not fit the trigger node it targets; carries every problem found."""

    status_code = 400
    default_code = "test_run_payload_invalid"

    def __init__(self, messages: list[str]):
        super().__init__(detail={"payload": messages}, code=self.default_code)


class ExportEntitiesNotFoundError(CustomAPIExeption):
    """An export named an id that is no item the caller may export from the active organization.

    404, like any other organization's row: the message names no id, so it tells
    nothing about which ids exist in another organization, or which one is missing.
    """

    status_code = 404
    default_code = "export_entities_not_found"
    default_detail = "Some entity IDs do not exist"


class TooManyTransferJobsError(CustomAPIExeption):
    """Starting a transfer job would pass the caller's or the organization's unfinished-job limit."""

    status_code = 429
    default_code = "too_many_jobs"
    default_detail = "Too many exports or imports are running; wait for one to finish."


class TransferJobRequiresUserError(CustomAPIExeption):
    """The caller is no user (a system API key, a plugin service account) who could own a job.

    A job runs with its creator's permissions and only its creator may read it,
    so a caller with no user row cannot start one.
    """

    status_code = 403
    default_code = "transfer_job_requires_user"
    default_detail = "Exports and imports are started by a user or a personal API key."


class TransferJobNotReadyError(CustomAPIExeption):
    """The job's archive cannot be downloaded: it is not a completed export."""

    status_code = 409
    default_code = "job_not_ready"
    default_detail = "The job has no archive to download yet."


class TransferJobArchiveRemovedError(CustomAPIExeption):
    """The export completed, but its archive was deleted to make room for the creator's newer ones."""

    status_code = 410
    default_code = "archive_removed"
    default_detail = "This archive was deleted to make room for newer exports. Export again."


class TransferJobRunningError(CustomAPIExeption):
    """The job cannot be deleted while it runs; it can once it has finished."""

    status_code = 409
    default_code = "job_running"
    default_detail = "The job is running; it can be removed once it has finished."


class TooManySessionsToExportError(CustomAPIExeption):
    """A session export by filters matches more sessions than one export job may carry."""

    status_code = 400
    default_code = "too_many_sessions"

    def __init__(self, limit: int):
        super().__init__(
            detail=f"More than {limit} sessions match these filters; narrow them and export again."
        )


class UseImportJobError(CustomAPIExeption):
    """A `.zip` carrying knowledge collections was sent to a synchronous import.

    Only an import job reads a collection's files out of an archive. The message
    names the import job that takes the archive's main entity.
    """

    status_code = 400
    default_code = "use_import_job"
    default_detail = "This archive carries knowledge collections; import it as an import job."

    _JOB_BY_MAIN_ENTITY = {
        EntityType.GRAPH: "a flow import job",
        EntityType.SOURCE_COLLECTION: "a knowledge collection import job",
        EntityType.AGENT_DEFINITION: "an agent import job",
    }

    def __init__(self, main_entity: object = None):
        # The main entity is read from an uploaded file, so it may be any JSON value.
        job = self._JOB_BY_MAIN_ENTITY.get(main_entity) if isinstance(main_entity, str) else None
        super().__init__(
            detail=(
                f"This archive carries knowledge collections; import it as {job}." if job else None
            )
        )


class ImportArchiveTooLargeError(CustomAPIExeption):
    """An import upload is larger than `MAX_KNOWLEDGE_ARCHIVE_SIZE`."""

    status_code = 413
    default_code = "archive_too_large"
    default_detail = "The archive is larger than the import size limit."


class ImportArchiveRejectedError(CustomAPIExeption):
    """An uploaded archive an import job would refuse; refused before the job is created.

    Carries the code the import itself reports for the same archive (`invalid_archive`,
    `use_sync_import`, ...), so a client sees one code whether the archive is refused
    at upload or by the job.
    """

    status_code = 400
    default_code = "invalid_file"

    def __init__(self, code: str, message: str):
        super().__init__(detail=message, code=code)


class ToolUpdateBreaksConnectionsError(CustomAPIExeption):
    """A tool update would leave some of its surface connections unable to run.

    409: the update is valid, but it makes a setting required that those connections
    don't set. The error's `context` lists them under `broken_connections`; sending the update
    again with `?confirm_broken_connections=true` saves it anyway.
    """

    status_code = 409
    default_code = "tool_update_breaks_connections"
    default_detail = (
        "This change makes a setting required that some agents' connections of this tool "
        "don't set, so they would fail to run. Set it in those connections, or confirm "
        "to save anyway."
    )

    def __init__(self, broken_connections: list[dict]):
        super().__init__()
        self.context = {"broken_connections": broken_connections}


class SessionNotRunningError(CustomAPIExeption):
    """Crew tried to pause a session that is no longer running (stopped meanwhile); crew drops it."""

    status_code = 409
    default_code = "session_not_running"
    default_detail = "The session is not running."


class CheckpointTooLargeError(CustomAPIExeption):
    """The pause body is over `SESSION_CHECKPOINT_MAX_BYTES`; crew ends the session as an error."""

    status_code = 413
    default_code = "checkpoint_too_large"
    default_detail = "Session state is too large to pause."


class ApprovalAlreadyDecidedError(CustomAPIExeption):
    """The approval request left `pending` before this decision: decided, timed out or cancelled.

    `context` carries the request's `status` and who decided it (`decided_by_display`,
    null when nobody did).
    """

    status_code = 409
    default_code = "already_decided"
    default_detail = "This request is already decided."

    def __init__(self, *, status: str, decided_by_display: str | None):
        super().__init__()
        self.context = {"status": status, "decided_by_display": decided_by_display}


class ApproversNeedRunPermissionError(CustomAPIExeption):
    """A write would add or change Human approval node approvers without USE on flows.

    Approvers decide how the flow runs, so changing them needs the permission to run it.
    """

    status_code = 403
    default_code = "approvers_need_run_permission"
    default_detail = (
        "Approvers decide how the flow runs, so changing them requires the Use permission on flows."
    )


class ApproversNeedMemberViewPermissionError(CustomAPIExeption):
    """A write would add or change Human approval node approvers without READ on memberships.

    Picking approvers means seeing who the org's members are.
    """

    status_code = 403
    default_code = "approvers_need_member_view_permission"
    default_detail = "Changing approvers needs permission to view members."


class DecisionDoesNotFitFormError(CustomAPIExeption):
    """A Boolean form takes `approved` or `rejected` and no answer; the others take an answer."""

    status_code = 400
    default_code = "decision_does_not_fit_form"
    default_detail = "This decision does not fit the request's form."


class SessionNotWaitingError(CustomAPIExeption):
    """An approval request is still open, but its session no longer waits for it."""

    status_code = 409
    default_code = "session_not_waiting"
    default_detail = "The session no longer waits for this decision."


class WaitingSessionsExistError(CustomAPIExeption):
    """The flow change would break sessions that wait for approval; `context.count` says how many.

    Sending the change again with `stop_waiting_sessions: true` stops them and makes it.
    """

    status_code = 409
    default_code = "waiting_sessions_exist"
    default_detail = "Sessions of this flow are waiting for approval. Continuing stops them."

    def __init__(self, count: int):
        super().__init__()
        self.context = {"count": count}
