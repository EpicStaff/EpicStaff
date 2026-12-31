from datetime import datetime
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from .agent_service import CollectionSpec, S3FileSpec
from .ai_providers import LLMData
from .decision_models import DecisionConfigData, DecisionQuestion, PromptKind
from .knowledge import RagSearchConfig
from .storage_scope import StorageScopedData
from .surfaces import CombinedSurfaceData
from .tools import BaseToolData, PythonCodeData


class PythonNodeData(BaseModel):
    node_name: str
    python_code: PythonCodeData
    input_map: dict[str, Any]
    output_variable_path: str | None = None

    model_config = ConfigDict(from_attributes=True)


class KnowledgeNodeData(BaseModel):
    node_name: str
    collection_id: int | None = None
    rag_type_id: str | None = None
    query: str
    rag_search_config: RagSearchConfig | None = None
    input_map: dict[str, Any]
    output_variable_path: str | None = None
    embedder_api_key: str | None = None
    embedder_api_key_secret_id: int | None = Field(default=None, exclude=True)
    llm_api_key: str | None = None
    llm_api_key_secret_id: int | None = Field(default=None, exclude=True)
    # Raw `epicstaff_secret(<name>)` markers until SecretResolver fills the
    # published copy; the persisted graph_schema keeps the markers. Connections are
    # keyed by LiteLLM argument (`api_base`...).
    embedder_extra_headers: dict[str, str] | None = None
    llm_extra_headers: dict[str, str] | None = None
    embedder_connection: dict[str, str] | None = None
    embedder_parameters: dict[str, Any] | None = None
    llm_connection: dict[str, str] | None = None
    llm_parameters: dict[str, Any] | None = None
    # The LiteLLM argument each API key is sent as (`oci_key` for OCI).
    embedder_main_secret_argument: str = "api_key"
    llm_main_secret_argument: str = "api_key"
    # When the knowledge service is down, busy or the RAG is not ready yet, output a note that
    # the search is unavailable and go on instead of failing the run; crew's KnowledgeNode
    # decides which failures qualify.
    continue_on_search_error: bool = False

    model_config = ConfigDict(from_attributes=True)


class FileExtractorNodeData(StorageScopedData):
    node_name: str
    input_map: dict[str, Any]
    output_variable_path: str | None = None
    use_storage: bool = True
    """File extractor nodes always require storage access."""

    model_config = ConfigDict(from_attributes=True)


class KeyValueNodeData(BaseModel):
    node_name: str
    key_value_table_id: int | None = None
    mode: Literal["read", "write", "delete"]
    entries: list[dict[str, Any]] = Field(default_factory=list)
    input_map: dict[str, Any]
    output_variable_path: str | None = None

    model_config = ConfigDict(from_attributes=True)


class AudioTranscriptionNodeData(StorageScopedData):
    node_name: str
    input_map: dict[str, Any]
    output_variable_path: str | None = None
    use_storage: bool = True
    """Audio transcription nodes always require storage access."""

    model_config = ConfigDict(from_attributes=True)


class ConditionData(BaseModel):
    condition: str

    model_config = ConfigDict(from_attributes=True)


class ConditionGroupData(BaseModel):
    group_name: str
    group_type: Literal["simple", "complex"]
    expression: str | None = None
    manipulation: str | None = None
    condition_list: list[ConditionData] = []
    next_node: str | None = None

    model_config = ConfigDict(from_attributes=True)


class DecisionTableNodeData(BaseModel):
    node_name: str
    conditional_group_list: list[ConditionGroupData] = []
    default_next_node: str | None = None
    next_error_node: str | None = None

    model_config = ConfigDict(from_attributes=True)


class PromptConfigData(BaseModel):
    prompt_text: str
    llm_id: int | None = None
    output_schema: dict[str, Any] | str = {}
    result_variable: str = "prompt_result"
    variable_mappings: dict[str, str] = {}
    llm_data: LLMData | None = None
    kind: PromptKind = "llm"
    # A decision model entry whose config was deleted arrives with None; crew fails the entry at run time.
    decision_config: DecisionConfigData | None = None
    # Each question is still validated here (strict discriminated model). Only the dict-level
    # rules (min_length, identifier names) of the save-time adapter are skipped: stored data
    # is safe because save and import both run that adapter.
    questions: dict[str, DecisionQuestion] = {}
    input_map: dict[str, str] = {}


class ClassificationConditionGroupData(BaseModel):
    group_name: str
    expression: str | None = None
    prompt_id: str | None = None
    manipulation: str | None = None
    continue_flag: bool = False
    next_node: str | None = None
    dock_visible: bool = True
    order: int = 0
    field_expressions: dict[str, str] = {}
    field_manipulations: dict[str, str] = {}


class ClassificationDecisionTableNodeData(BaseModel):
    node_name: str
    pre_python_code: PythonCodeData | None = None
    pre_input_map: dict[str, str] = {}
    pre_output_variable_path: str | None = None
    post_python_code: PythonCodeData | None = None
    post_input_map: dict[str, str] = {}
    post_output_variable_path: str | None = None
    condition_groups: list[ClassificationConditionGroupData] = []
    prompts: dict[str, PromptConfigData] = {}
    default_next_node: str | None = None
    next_error_node: str | None = None
    fallback_llm_config_id: int | None = None
    fallback_llm: LLMData | None = None
    """Retried once when an LLM prompt's own config fails with a provider-side error."""
    fallback_llm_warning: str | None = None
    """Set when the configured fallback was dropped at session build, so the
    run continues without one."""


class AgentDefinitionData(BaseModel):
    id: int
    name: str
    description: str = ""
    instructions: str = ""
    llm_config_id: int | None = None
    fallback_llm_config_id: int | None = None
    max_iter: int | None = None
    max_rpm: int | None = None
    max_execution_time: int | None = None
    max_retry_limit: int | None = None
    default_temperature: float | None = None
    max_tool_calls: int | None = None
    tool_timeout: int | None = None
    max_consecutive_failures: int | None = None
    schema_max_retries: int | None = None
    llm: LLMData | None = None
    fallback_llm: LLMData | None = None
    fallback_llm_warning: str | None = None
    """Set when the configured fallback was dropped at session build, so the
    run continues without one."""

    model_config = ConfigDict(from_attributes=True)


class TaskNodeData(BaseModel):
    node_name: str
    agent_definition: AgentDefinitionData | None = None
    instructions: str = ""
    input_map: dict[str, Any] = {}
    output_variable_path: str | None = None
    output_schema: dict[str, Any] = {}
    remember_output: bool = False
    surface: CombinedSurfaceData = CombinedSurfaceData()
    tools: list[BaseToolData] = []
    collections: list[CollectionSpec] = []
    s3_files: list[S3FileSpec] = []
    # The key of the node's account (see `SessionData.storage_credentials_by_access_key`),
    # which its storage-using python tools run with; None when no tool uses storage.
    storage_access_key: str | None = None

    model_config = ConfigDict(from_attributes=True)


class AgentNodeTaskData(BaseModel):
    name: str
    order: int
    instructions: str = ""
    output_schema: dict[str, Any] = {}
    context_tasks: list[str] = []

    model_config = ConfigDict(from_attributes=True)


class AgentNodeData(BaseModel):
    node_name: str
    agent_definition: AgentDefinitionData | None = None
    input_map: dict[str, Any] = {}
    output_variable_path: str | None = None
    surface: CombinedSurfaceData = CombinedSurfaceData()
    tools: list[BaseToolData] = []
    collections: list[CollectionSpec] = []
    s3_files: list[S3FileSpec] = []
    # The key of the node's account (see `SessionData.storage_credentials_by_access_key`),
    # which its storage-using python tools run with; None when no tool uses storage.
    storage_access_key: str | None = None
    tasks: list[AgentNodeTaskData] = []

    model_config = ConfigDict(from_attributes=True)


class EndNodeData(BaseModel):
    node_name: str
    output_map: dict[str, Any]

    model_config = ConfigDict(from_attributes=True)


class EdgeData(BaseModel):
    start_key: str
    end_key: str

    model_config = ConfigDict(from_attributes=True)


class WebhookTriggerNodeData(BaseModel):
    node_name: str
    python_code: PythonCodeData

    model_config = ConfigDict(from_attributes=True)


class TelegramTriggerNodeFieldData(BaseModel):
    parent: Literal["message", "callback_query"]
    field_name: str
    variable_path: str

    model_config = ConfigDict(from_attributes=True)


class TelegramTriggerNodeData(BaseModel):
    node_name: str
    field_list: list[TelegramTriggerNodeFieldData] = []

    model_config = ConfigDict(from_attributes=True)


class ScheduleTriggerNodeData(BaseModel):
    node_name: str
    run_mode: Literal["once", "repeat"] | None = None
    start_date_time: str | None = None
    every: int | None = None
    unit: Literal["seconds", "minutes", "hours", "days", "weeks", "months"] | None = None
    weekdays: list[str] = []
    end_type: Literal["never", "on_date", "after_n_runs"] | None = None
    end_date_time: str | None = None
    max_runs: int | None = None

    model_config = ConfigDict(from_attributes=True)


class SubGraphNodeData(BaseModel):
    id: int
    node_name: str
    subgraph_id: int
    separate_session: bool = False
    input_map: dict[str, Any]
    output_variable_path: str | None = None

    model_config = ConfigDict(from_attributes=True)


class HumanApprovalNodeData(BaseModel):
    """A Human approval node as crew runs it.

    The routes are runtime node names, or None for END. The approvers are not sent: crew
    only pauses, and Django notifies them. `id` is the Django node id; crew sends it back
    as the pause request's `node_id`. `has_approvers` is False when no listed approver is
    still an active member. Django refuses to start such a flow, so only a resumed session
    carries it: crew fails the session at that node, unless it is the one that paused.
    """

    id: int
    node_name: str
    input_map: dict[str, Any]
    output_variable_path: str | None = None
    message: str
    has_approvers: bool = True
    response_type: Literal["boolean", "choices", "text"] = "boolean"
    choices: list[str] = []
    allow_multiple_choices: bool = False
    allow_other_answer: bool = False
    timeout_enabled: bool = False
    approved_next_node: str | None = None
    rejected_next_node: str | None = None
    answered_next_node: str | None = None
    timeout_next_node: str | None = None

    model_config = ConfigDict(from_attributes=True)


class GraphData(BaseModel):
    graph_id: int | None = None
    name: str
    webhook_trigger_node_data_list: list[WebhookTriggerNodeData] = []
    python_node_list: list[PythonNodeData] = []
    knowledge_node_list: list[KnowledgeNodeData] = []
    file_extractor_node_list: list[FileExtractorNodeData] = []
    key_value_node_list: list[KeyValueNodeData] = []
    audio_transcription_node_list: list[AudioTranscriptionNodeData] = []
    subgraph_node_list: list[SubGraphNodeData] = []
    task_node_list: list[TaskNodeData] = []
    agent_node_list: list[AgentNodeData] = []
    edge_list: list[EdgeData] = []
    decision_table_node_list: list[DecisionTableNodeData] = []
    classification_decision_table_node_list: list[ClassificationDecisionTableNodeData] = []
    human_approval_node_list: list[HumanApprovalNodeData] = []
    entrypoint: str
    end_node: EndNodeData | None
    telegram_trigger_node_data_list: list[TelegramTriggerNodeData] = []
    schedule_trigger_node_data_list: list[ScheduleTriggerNodeData] = []

    model_config = ConfigDict(from_attributes=True)


class SubGraphData(BaseModel):
    id: int
    data: GraphData
    initial_state: dict[str, Any] = {}

    model_config = ConfigDict(from_attributes=True)


class ScheduleTriggerNodePayload(BaseModel):
    """Flat projection of a schedule trigger node."""

    id: int
    node_name: str
    graph: int = Field(validation_alias=AliasChoices("graph_id", "graph"))
    is_active: bool
    timezone: str = "UTC"
    run_mode: Literal["once", "repeat"] | None = None
    start_date_time: datetime | None = None
    every: int | None = None
    unit: Literal["seconds", "minutes", "hours", "days", "weeks", "months"] | None = None
    weekdays: list[str] | None = None
    end_type: Literal["never", "on_date", "after_n_runs"] | None = None
    end_date_time: datetime | None = None
    max_runs: int | None = None
    current_runs: int = 0

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class ScheduleTriggerNodeDeletePayload(BaseModel):
    """Minimal payload for delete events on SCHEDULE_CHANNEL."""

    id: int

    model_config = ConfigDict(from_attributes=True)


class ScheduleTriggerNodeUpdateData(BaseModel):
    """Inner action+node pair carried by ScheduleTriggerNodeUpdateMessage."""

    action: Literal["create", "update", "delete"]
    node: ScheduleTriggerNodePayload | ScheduleTriggerNodeDeletePayload

    model_config = ConfigDict(from_attributes=True)


class ScheduleTriggerNodeUpdateMessage(BaseModel):
    """Envelope published on SCHEDULE_CHANNEL."""

    action: Literal["node_update"] = "node_update"
    data: ScheduleTriggerNodeUpdateData

    model_config = ConfigDict(from_attributes=True)
