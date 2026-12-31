"""What the import review lists from the tools of a file.

Registered with `register_review_projector` from `ToolsConfig.ready()`.
"""

from import_export.enums import EntityType
from import_export.services.inspect_service import register_review_projector
from tables.import_export.secret_names import declared_secret_names, names_used_when_created


def _project_python_code_tools(entities: list, data: dict, *, org_id: int | None = None) -> list:
    items = []
    for entry in entities:
        if not isinstance(entry, dict):
            continue
        items.append(
            {
                "kind": "python_code_tool",
                "name": entry.get("name"),
                "description": entry.get("description"),
                "python_code": entry.get("python_code"),
                "variables": entry.get("variables"),
                "secret_names": declared_secret_names(entry),
            }
        )
    return items


def _project_mcp_tools(entities: list, data: dict, *, org_id: int | None = None) -> list:
    items = []
    for entry in entities:
        if not isinstance(entry, dict):
            continue
        items.append(
            {
                "kind": "mcp_tool",
                "name": entry.get("name"),
                "transport": entry.get("transport"),
                "secret_names": names_used_when_created(EntityType.MCP_TOOL, entry),
            }
        )
    return items


def register_tools_review_projectors() -> None:
    """Register the review projector of every tool type."""
    register_review_projector(EntityType.PYTHON_CODE_TOOL, _project_python_code_tools)
    register_review_projector(EntityType.MCP_TOOL, _project_mcp_tools)
