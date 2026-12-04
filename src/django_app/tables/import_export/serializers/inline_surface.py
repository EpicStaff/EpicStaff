import json

from rest_framework.exceptions import ValidationError

from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.serializers.surface_knowledge import (
    SEARCH_CONFIG_RELATIONS,
    serialize_knowledge,
)
from tables.models.python_models import PythonCodeTool
from tables.services.secrets.exceptions import SecretUseDeniedError
from tables.services.secrets.secret_use_checks import check_new_connection_settings
from tables.services.secrets.secret_use_service import SecretActor

# A python tool connection as an export file carries it. Secret markers in `settings`
# travel as written: they hold secret names, never values.
PYTHON_TOOL_CONNECTION_FIELDS = ("python_tool_id", "mode", "name", "description", "settings")


def serialize_inline_surface(inline_surface) -> dict:
    return {
        "instructions": inline_surface.instructions,
        "tools": {
            EntityType.PYTHON_CODE_TOOL: list(
                inline_surface.python_tools.values(*PYTHON_TOOL_CONNECTION_FIELDS)
            ),
            EntityType.MCP_TOOL: list(inline_surface.mcp_tools.values("mcp_tool_id", "mode")),
        },
        "knowledge": serialize_knowledge(
            inline_surface.knowledge.select_related("collection", *SEARCH_CONFIG_RELATIONS)
        ),
    }


def remap_python_tool_connections(entries: list[dict], id_mapper: IDMapper) -> list[dict]:
    """Return a file's python tool connections, pointing at this installation's tools.

    A connection whose tool was neither imported nor matched is dropped. A file
    exported before connections had a name, description and settings gives empty ones.
    """
    connections = []
    for entry in entries:
        new_id = id_mapper.get_or_none(EntityType.PYTHON_CODE_TOOL, entry["python_tool_id"])
        if new_id is None:
            continue
        connections.append(
            {
                "python_tool_id": new_id,
                "mode": entry["mode"],
                "name": entry.get("name") or "",
                "description": entry.get("description") or "",
                "settings": entry.get("settings") or {},
            }
        )
    return connections


def python_tool_connection_key(connection) -> tuple:
    """Return what a stored or remapped connection is compared on when matching surfaces."""
    if isinstance(connection, dict):
        values = connection
    else:
        values = {field: getattr(connection, field) for field in PYTHON_TOOL_CONNECTION_FIELDS}
    return (
        values["python_tool_id"],
        values["mode"],
        values["name"],
        values["description"],
        json.dumps(values["settings"], sort_keys=True),
    )


def create_python_tool_connections(
    model, owner: dict, connections: list[dict], *, user, org_id: int | None
) -> None:
    """Create remapped `connections` on `owner`, once `user` may reference their secrets.

    Every imported connection is new, so a secret marker in its settings needs
    secrets:USE. Without a user there is no one to hold it, so such a connection is
    denied, as an imported model config with markers is.

    Raises:
        ValidationError: A connection's settings need secrets:USE the user lacks. It
            leaves the import's transaction, rolling the import back.
    """
    tools = PythonCodeTool.objects.select_related("python_code").in_bulk(
        {connection["python_tool_id"] for connection in connections}
    )
    actor = SecretActor.for_user(user, org_id)
    try:
        check_new_connection_settings(
            actor,
            [
                {
                    "python_tool": tools[connection["python_tool_id"]],
                    "settings": connection["settings"],
                }
                for connection in connections
            ],
            ("python_tools",),
        )
    except SecretUseDeniedError as denial:
        raise ValidationError(denial.field_errors()) from denial
    model.objects.bulk_create([model(**owner, **connection) for connection in connections])
