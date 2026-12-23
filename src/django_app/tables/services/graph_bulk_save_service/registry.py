from dataclasses import dataclass, field

from tables.models.graph_models import (
    AgentNode,
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    DecisionTableNode,
    Edge,
    EndNode,
    FileExtractorNode,
    GraphNote,
    HumanApprovalNode,
    KeyValueNode,
    KnowledgeNode,
    PythonNode,
    ScheduleTriggerNode,
    StartNode,
    SubGraphNode,
    TaskNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.serializers.graph_bulk_save_serializers import (
    AgentNodeBulkSerializer,
    AudioTranscriptionNodeBulkSerializer,
    ClassificationDecisionTableNodeBulkSerializer,
    DecisionTableNodeBulkSerializer,
    EndNodeBulkSerializer,
    FileExtractorNodeBulkSerializer,
    GraphNoteBulkSerializer,
    HumanApprovalNodeBulkSerializer,
    KeyValueNodeBulkSerializer,
    KnowledgeNodeBulkSerializer,
    PythonNodeBulkSerializer,
    ScheduleTriggerNodeBulkSerializer,
    StartNodeBulkSerializer,
    SubGraphNodeBulkSerializer,
    TaskNodeBulkSerializer,
    TelegramTriggerNodeBulkSerializer,
    WebhookTriggerNodeBulkSerializer,
)
from tables.services.graph_bulk_save_service.factories import (
    ClassificationDecisionTableNodeSaveableFactory,
    DecisionTableNodeSaveableFactory,
    DefaultNodeSaveableFactory,
    HumanApprovalNodeSaveableFactory,
    KnowledgeNodeSaveableFactory,
    NodeSaveableFactory,
)
from tables.services.secrets.secret_use_checks import (
    SecretUseCheck,
    check_agent_node_write,
    check_cdt_node_write,
    check_python_node_write,
    check_task_node_write,
    check_telegram_trigger_node_write,
    check_webhook_trigger_node_write,
)
from tables.services.storage_grants.slots import FILE_NODE_MODELS, STORAGE_GRANT_SLOTS
from tables.services.storage_grants.write_checks import (
    StorageGrantCheck,
    storage_grant_check_for,
)

# Singletons — factories are stateless.
_DEFAULT_FACTORY = DefaultNodeSaveableFactory()
_CLASSIFICATION_DT_FACTORY = ClassificationDecisionTableNodeSaveableFactory()
_DECISION_TABLE_FACTORY = DecisionTableNodeSaveableFactory()
_KNOWLEDGE_FACTORY = KnowledgeNodeSaveableFactory()
_HUMAN_APPROVAL_FACTORY = HumanApprovalNodeSaveableFactory()


@dataclass
class NodeTypeConfig:
    """NodeTypeConfig contains all required data about one node type"""

    list_key: str  # key in the request payload, e.g. "agent_node_list"
    delete_key: str  # key in the deleted dict, e.g. "agent_node_ids"
    model_class: type  # Django model class, e.g. AgentNode
    serializer_class: type  # bulk serializer class, e.g. AgentNodeBulkSerializer
    saveable_factory: NodeSaveableFactory = field(default=None)
    # A trigger node: it starts flow runs on its own (webhook call, Telegram
    # message, schedule), so creating or editing one requires FLOWS.USE.
    starts_runs: bool = False
    # The node's `check_<entity>_write` from secret_use_checks, for a node type whose
    # writes can need secrets:USE. Called with the validated data before the save.
    secret_use_check: SecretUseCheck | None = None
    # The node's storage grant write check, set for every model in STORAGE_GRANT_SLOTS and
    # FILE_NODE_MODELS without being named here: a node type that carries grants, or reads
    # the flow's files, cannot be saved unchecked.
    storage_grant_check: StorageGrantCheck | None = field(default=None, init=False)

    def __post_init__(self):
        if self.saveable_factory is None:
            self.saveable_factory = _DEFAULT_FACTORY
        if self.model_class in STORAGE_GRANT_SLOTS or self.model_class in FILE_NODE_MODELS:
            self.storage_grant_check = storage_grant_check_for(self.model_class)


@dataclass
class EdgeDeleteConfig:
    """EdgeDeleteConfig contains required data for edge"""

    delete_key: str  # key in the deleted dict, e.g. "edge_ids"
    model_class: type  # Django model class, e.g. Edge


"""
NODE_TYPE_REGISTRY — single source of truth for all node types

To add a new node type:
  1. Add one BulkSerializer class in graph_bulk_save_serializers.py.
  2. Add one NodeTypeConfig line here; set starts_runs=True if the node
     starts flow runs by itself (a trigger), and secret_use_check if it
     references secrets.
  Everything else (service loop, serializer fields, deletions, temp_id
  scan) updates automatically.
"""

NODE_TYPE_REGISTRY: list[NodeTypeConfig] = [
    NodeTypeConfig(
        "python_node_list",
        "python_node_ids",
        PythonNode,
        PythonNodeBulkSerializer,
        secret_use_check=check_python_node_write,
    ),
    NodeTypeConfig(
        "file_extractor_node_list",
        "file_extractor_node_ids",
        FileExtractorNode,
        FileExtractorNodeBulkSerializer,
    ),
    NodeTypeConfig(
        "key_value_node_list",
        "key_value_node_ids",
        KeyValueNode,
        KeyValueNodeBulkSerializer,
    ),
    NodeTypeConfig(
        "audio_transcription_node_list",
        "audio_transcription_node_ids",
        AudioTranscriptionNode,
        AudioTranscriptionNodeBulkSerializer,
    ),
    NodeTypeConfig(
        "start_node_list",
        "start_node_ids",
        StartNode,
        StartNodeBulkSerializer,
    ),
    NodeTypeConfig(
        "end_node_list",
        "end_node_ids",
        EndNode,
        EndNodeBulkSerializer,
    ),
    NodeTypeConfig(
        "subgraph_node_list",
        "subgraph_node_ids",
        SubGraphNode,
        SubGraphNodeBulkSerializer,
    ),
    NodeTypeConfig(
        "classification_decision_table_node_list",
        "classification_decision_table_node_ids",
        ClassificationDecisionTableNode,
        ClassificationDecisionTableNodeBulkSerializer,
        saveable_factory=_CLASSIFICATION_DT_FACTORY,
        secret_use_check=check_cdt_node_write,
    ),
    NodeTypeConfig(
        "decision_table_node_list",
        "decision_table_node_ids",
        DecisionTableNode,
        DecisionTableNodeBulkSerializer,
        saveable_factory=_DECISION_TABLE_FACTORY,
    ),
    NodeTypeConfig(
        "graph_note_list",
        "graph_note_ids",
        GraphNote,
        GraphNoteBulkSerializer,
    ),
    NodeTypeConfig(
        "knowledge_node_list",
        "knowledge_node_ids",
        KnowledgeNode,
        KnowledgeNodeBulkSerializer,
        saveable_factory=_KNOWLEDGE_FACTORY,
    ),
    NodeTypeConfig(
        "webhook_trigger_node_list",
        "webhook_trigger_node_ids",
        WebhookTriggerNode,
        WebhookTriggerNodeBulkSerializer,
        starts_runs=True,
        secret_use_check=check_webhook_trigger_node_write,
    ),
    NodeTypeConfig(
        "telegram_trigger_node_list",
        "telegram_trigger_node_ids",
        TelegramTriggerNode,
        TelegramTriggerNodeBulkSerializer,
        starts_runs=True,
        secret_use_check=check_telegram_trigger_node_write,
    ),
    NodeTypeConfig(
        "schedule_trigger_node_list",
        "schedule_trigger_node_ids",
        ScheduleTriggerNode,
        ScheduleTriggerNodeBulkSerializer,
        starts_runs=True,
    ),
    NodeTypeConfig(
        "task_node_list",
        "task_node_ids",
        TaskNode,
        TaskNodeBulkSerializer,
        secret_use_check=check_task_node_write,
    ),
    NodeTypeConfig(
        "agent_node_list",
        "agent_node_ids",
        AgentNode,
        AgentNodeBulkSerializer,
        secret_use_check=check_agent_node_write,
    ),
    NodeTypeConfig(
        "human_approval_node_list",
        "human_approval_node_ids",
        HumanApprovalNode,
        HumanApprovalNodeBulkSerializer,
        saveable_factory=_HUMAN_APPROVAL_FACTORY,
    ),
]


# The trigger node types, by graph relation (`<type>_node_list`) and by model. Every
# "is this a trigger node" decision (the flows:USE checks in tables/services/
# trigger_nodes.py) derives from `starts_runs` through these.
TRIGGER_NODE_LIST_KEYS: frozenset[str] = frozenset(
    config.list_key for config in NODE_TYPE_REGISTRY if config.starts_runs
)
TRIGGER_NODE_MODELS: frozenset[type] = frozenset(
    config.model_class for config in NODE_TYPE_REGISTRY if config.starts_runs
)


"""
EDGE_DELETE_CONFIGS — edges must be deleted before nodes (FK constraints).
Kept separate from NODE_TYPE_REGISTRY because edges are not upserted via
this registry; they have their own validation path in the service.
"""

EDGE_DELETE_CONFIGS: list[EdgeDeleteConfig] = [
    EdgeDeleteConfig("edge_ids", Edge),
]
