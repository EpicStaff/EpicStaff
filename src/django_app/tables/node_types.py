from enum import StrEnum


class NodeType(StrEnum):
    """The type of a flow node, as an export file and a flow version name it.

    Each value is also an `import_export.enums.EntityType` value and a member of
    `import_export.constants.NODE_ENTITY_TYPES_IN_ORDER`; a new node type is added to all three.
    """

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
