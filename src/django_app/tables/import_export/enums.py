from enum import StrEnum


class EntityType(StrEnum):
    LLM_MODEL = "LLMModel"
    LLM_CONFIG = "LLMConfig"
    EMBEDDING_MODEL = "EmbeddingModel"
    EMBEDDING_CONFIG = "EmbeddingConfig"
    OPENAI_REALTIME_CONFIG = "OpenAIRealtimeConfig"
    ELEVENLABS_REALTIME_CONFIG = "ElevenLabsRealtimeConfig"
    GEMINI_REALTIME_CONFIG = "GeminiRealtimeConfig"
    DECISION_CONFIG = "DecisionConfig"
    CUSTOM_LIBRARY = "CustomLibrary"
    VENV = "Venv"
    PYTHON_CODE_TOOL = "PythonCodeTool"
    MCP_TOOL = "MCPTool"
    WEBHOOK_TRIGGER = "WebhookTrigger"
    # CrewAI-era types, kept only so old export files still parse; no strategy handles them.
    AGENT = "Agent"
    CREW = "Project"
    GRAPH = "Flow"
    SESSION = "Session"
    LABEL = "Label"
    AUDIT_FILTER_PRESET = "AuditFilterPreset"
    AGENT_DEFINITION = "AgentDefinition"
    SURFACE = "Surface"
    SOURCE_COLLECTION = "SourceCollection"

    # Kept only so old export files still parse; no strategy handles them.
    AGENT_TAG = "AgentTag"
    CREW_TAG = "CrewTag"
    GRAPH_TAG = "GraphTag"
    LLM_MODEL_TAG = "LLMModelTag"
    LLM_CONFIG_TAG = "LLMConfigTag"
    EMBEDDING_MODEL_TAG = "EmbeddingModelTag"

    START_NODE = "StartNode"
    # Kept only so old export files still parse; no strategy handles it.
    CREW_NODE = "CrewNode"
    PYTHON_NODE = "PythonNode"
    AUDIO_TRANSCRIPTION_NODE = "AudioTranscriptionNode"
    FILE_EXTRACTOR_NODE = "FileExtractorNode"
    KEY_VALUE_NODE = "KeyValueNode"
    TELEGRAM_TRIGGER_NODE = "TelegramTriggerNode"
    WEBHOOK_TRIGGER_NODE = "WebhookTriggerNode"
    DECISION_TABLE_NODE = "DecisionTableNode"
    CLASSIFICATION_DECISION_TABLE_NODE = "ClassificationDecisionTableNode"
    SUBGRAPH_NODE = "SubgraphNode"
    END_NODE = "EndNode"
    NOTE_NODE = "GraphNote"
    SCHEDULE_TRIGGER_NODE = "ScheduleTriggerNode"
    KNOWLEDGE_NODE = "KnowledgeNode"
    AGENT_NODE = "AgentNode"
    TASK_NODE = "TaskNode"
    HUMAN_APPROVAL_NODE = "HumanApprovalNode"


class NodeType(StrEnum):
    START_NODE = "StartNode"
    # Kept only so old export files still parse; no strategy handles it.
    CREW_NODE = "CrewNode"
    PYTHON_NODE = "PythonNode"
    AUDIO_TRANSCRIPTION_NODE = "AudioTranscriptionNode"
    FILE_EXTRACTOR_NODE = "FileExtractorNode"
    KEY_VALUE_NODE = "KeyValueNode"
    TELEGRAM_TRIGGER_NODE = "TelegramTriggerNode"
    WEBHOOK_TRIGGER_NODE = "WebhookTriggerNode"
    DECISION_TABLE_NODE = "DecisionTableNode"
    CLASSIFICATION_DECISION_TABLE_NODE = "ClassificationDecisionTableNode"
    SUBGRAPH_NODE = "SubgraphNode"
    END_NODE = "EndNode"
    NOTE_NODE = "GraphNote"
    SCHEDULE_TRIGGER_NODE = "ScheduleTriggerNode"
    KNOWLEDGE_NODE = "KnowledgeNode"
    AGENT_NODE = "AgentNode"
    TASK_NODE = "TaskNode"
    HUMAN_APPROVAL_NODE = "HumanApprovalNode"


class ImportSkipReason(StrEnum):
    """Why an import left a file's entry out; the `reason` of each `skipped` entry."""

    # Its feature is switched off (the voice configs when realtime is off).
    DISABLED = "disabled"
    # No release reads this type any more (`constants.UNSUPPORTED_ENTITY_TYPES`).
    UNSUPPORTED = "unsupported"
    # This server has no `Provider` row for the model, or for the model of the config.
    PROVIDER_UNAVAILABLE = "provider_unavailable"
