import re

from tables.import_export.enums import EntityType, NodeType

IMPORT_VERSION = 8
# The first version an export can be a zip archive; an import job takes nothing older.
ARCHIVE_IMPORT_VERSION = 6

# What the v4->v5 converter needs to generate a venv name the sandbox accepts:
# `Venv.name` in src/sandbox_new/manager/domain/models.py. Used to build a name, never
# to validate one; the sandbox owns that rule. Change both together.
VENV_NAME_REFUSED_CHARACTERS = re.compile(r"[^A-Za-z0-9 _-]+")
VENV_NAME_MAX_LENGTH = 255

MAIN_ENTITY_KEY = "main_entity"
NODE_MAPPING_KEY = "node"
# A code object's field in the file listing the names of the secrets the code may read.
SECRET_NAMES_KEY = "secret_names"

# The main entity of a tools export, a file that may hold tools of every type below.
TOOLS_MAIN_ENTITY = "Tools"
# Every tool type by the key its ids have in the body of `POST /api/tools/export-jobs/`.
# A new type needs an entry here, its strategy and its own `ExportJobDefinition`, whose
# scope the tools export reuses.
TOOL_ENTITY_TYPES: dict[str, EntityType] = {
    "python_code_tools": EntityType.PYTHON_CODE_TOOL,
    "mcp_tools": EntityType.MCP_TOOL,
}

# Most rows a reuse lookup loads per file entry: the exact name first, then
# renamed copies newest first. Bounds what rows seeded under one name can cost.
# A match past the bound is missed and the import creates one copy; being the
# newest, that copy is inside the window on the next import. Never a wrong reuse.
MAX_REUSE_CANDIDATES = 50

# Most surface copies one file may make for agents that use a surface another
# agent owns, by count and by summed JSON size. Each copy is a full Surface row,
# so without a bound a small file can write gigabytes. A file over either bound is rejected.
MAX_BORROWED_SURFACE_COPIES = 500
MAX_BORROWED_SURFACE_COPY_BYTES = 5 * 1024 * 1024

# Most Label entries one file may carry. Each is a small row but costs several queries, and
# the file they come in may be a tools import of any size. An organization labels its items
# with tens of labels, so this leaves real exports far below it.
MAX_IMPORTED_LABELS = 1000

# Import-time only, never written to a file: the Surface entries an
# AgentDefinition entry owns, attached by nest_owned_surface_entries.
OWNED_SURFACE_ENTRIES_KEY = "owned_surface_entries"

NODE_ENTITY_TYPES = frozenset(EntityType(node_type) for node_type in NodeType)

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
