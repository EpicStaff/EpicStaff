from import_export.enums import EntityType
from import_export.models import TransferJob

# The main entity of a tools export, a file that may hold tools of every type below.
TOOLS_MAIN_ENTITY = TransferJob.MainEntity.TOOLS.value
# Every tool type by the key its ids have in the body of `POST /api/tools/export-jobs/`.
# A new type needs an entry here, its strategy and its own `ExportJobDefinition`, whose
# scope the tools export reuses.
TOOL_ENTITY_TYPES: dict[str, EntityType] = {
    "python_code_tools": EntityType.PYTHON_CODE_TOOL,
    "mcp_tools": EntityType.MCP_TOOL,
}
