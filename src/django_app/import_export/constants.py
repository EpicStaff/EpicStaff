import re

from import_export.enums import EntityType

IMPORT_VERSION = 8
# The first version an export can be a zip archive; an import job takes nothing older.
ARCHIVE_IMPORT_VERSION = 6

# What the v4->v5 converter needs to generate a venv name the sandbox accepts:
# `Venv.name` in src/sandbox_new/manager/domain/models.py. Used to build a name, never
# to validate one; the sandbox owns that rule. Change both together.
VENV_NAME_REFUSED_CHARACTERS = re.compile(r"[^A-Za-z0-9 _-]+")
VENV_NAME_MAX_LENGTH = 255

MAIN_ENTITY_KEY = "main_entity"
# The key under which an org-scoped export carries, on an entry that uses its organization's
# default LLM config, the file id of the config that default was (see
# `tables.import_export.default_model_choices`, the one place that interprets it).
SOURCE_DEFAULT_LLM_CONFIG_KEY = "source_default_llm_config"
NODE_MAPPING_KEY = "node"
# A code object's field in the file listing the names of the secrets the code may read.
SECRET_NAMES_KEY = "secret_names"

# Most rows a reuse lookup loads per file entry: the exact name first, then
# renamed copies newest first. Bounds what rows seeded under one name can cost.
# A match past the bound is missed and the import creates one copy; being the
# newest, that copy is inside the window on the next import. Never a wrong reuse.
MAX_REUSE_CANDIDATES = 50

# The entity types of flow nodes, in the order `tables.node_types.NodeType` lists them. A full
# export nests them in its `Flow` entries; a partial export lists them at the top level. The
# framework names them itself so that it needs no flow model; a new node type is added here,
# to `EntityType` and to `NodeType`.
NODE_ENTITY_TYPES_IN_ORDER = (
    EntityType.START_NODE,
    EntityType.CREW_NODE,
    EntityType.PYTHON_NODE,
    EntityType.AUDIO_TRANSCRIPTION_NODE,
    EntityType.FILE_EXTRACTOR_NODE,
    EntityType.KEY_VALUE_NODE,
    EntityType.TELEGRAM_TRIGGER_NODE,
    EntityType.WEBHOOK_TRIGGER_NODE,
    EntityType.DECISION_TABLE_NODE,
    EntityType.CLASSIFICATION_DECISION_TABLE_NODE,
    EntityType.SUBGRAPH_NODE,
    EntityType.END_NODE,
    EntityType.NOTE_NODE,
    EntityType.SCHEDULE_TRIGGER_NODE,
    EntityType.KNOWLEDGE_NODE,
    EntityType.AGENT_NODE,
    EntityType.TASK_NODE,
    EntityType.HUMAN_APPROVAL_NODE,
)
NODE_ENTITY_TYPES = frozenset(NODE_ENTITY_TYPES_IN_ORDER)

# The CrewAI-era types: their models and strategies are gone, but an old file can still
# carry them, as top-level entries or (CREW_NODE) as a flow's nodes. An import leaves them
# out and reports each as skipped with the reason "unsupported"
# (`preparation.leave_out_skipped_entities`). The one list of what counts as unsupported.
UNSUPPORTED_ENTITY_TYPES = frozenset(
    {
        EntityType.AGENT,
        EntityType.AGENT_TAG,
        EntityType.CREW,
        EntityType.CREW_TAG,
        EntityType.CREW_NODE,
    }
)

# Entities will be imported from top to bottom based on this list.
# The unsupported types stay listed so the order of the file's other types is unchanged.
DEPENDENCY_ORDER = (
    # First: a venv installs custom libraries by name, so they must exist before it.
    EntityType.CUSTOM_LIBRARY,
    # Then: the code entities below carry a venv id that must already be mapped.
    EntityType.VENV,
    EntityType.LABEL,
    EntityType.AGENT_TAG,
    EntityType.CREW_TAG,
    EntityType.GRAPH_TAG,
    EntityType.LLM_MODEL_TAG,
    EntityType.LLM_CONFIG_TAG,
    EntityType.EMBEDDING_MODEL_TAG,
    EntityType.LLM_MODEL,
    EntityType.LLM_CONFIG,
    EntityType.DECISION_CONFIG,
    EntityType.EMBEDDING_MODEL,
    EntityType.EMBEDDING_CONFIG,
    EntityType.SOURCE_COLLECTION,
    EntityType.OPENAI_REALTIME_CONFIG,
    EntityType.ELEVENLABS_REALTIME_CONFIG,
    EntityType.GEMINI_REALTIME_CONFIG,
    EntityType.PYTHON_CODE_TOOL,
    EntityType.MCP_TOOL,
    EntityType.SURFACE,
    EntityType.LABEL,
    EntityType.AUDIT_FILTER_PRESET,
    EntityType.AGENT,
    EntityType.AGENT_DEFINITION,
    EntityType.CREW,
    EntityType.WEBHOOK_TRIGGER,
    EntityType.GRAPH,
    EntityType.START_NODE,
    EntityType.CREW_NODE,
    EntityType.PYTHON_NODE,
    EntityType.AUDIO_TRANSCRIPTION_NODE,
    EntityType.FILE_EXTRACTOR_NODE,
    EntityType.KEY_VALUE_NODE,
    EntityType.TELEGRAM_TRIGGER_NODE,
    EntityType.WEBHOOK_TRIGGER_NODE,
    EntityType.DECISION_TABLE_NODE,
    EntityType.CLASSIFICATION_DECISION_TABLE_NODE,
    EntityType.SUBGRAPH_NODE,
    EntityType.END_NODE,
    EntityType.NOTE_NODE,
    EntityType.SCHEDULE_TRIGGER_NODE,
    EntityType.AGENT_NODE,
    EntityType.TASK_NODE,
    EntityType.HUMAN_APPROVAL_NODE,
)
