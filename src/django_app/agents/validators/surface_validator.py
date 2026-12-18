from __future__ import annotations

import re
from collections import Counter

from tables.models.knowledge_models.collection_models import BaseRagType
from utils.secret_marker import SECRET_MARKER_PATTERN

from agents.exceptions import SurfaceValidationError
from agents.models.surface_models import ToolMode

_SECRET_MARKER_RE = re.compile(SECRET_MARKER_PATTERN)
_USER_SET_INPUT_TYPES = ("user_input", "mixed")
# Mirrors the agent service's sanitize_tool_name: the services share no code.
_INVALID_TOOL_NAME_CHARS = re.compile(r"[^A-Za-z0-9_-]")


def agent_tool_name(name: str) -> str:
    """Return the function name the agent gives a tool called `name`."""
    cleaned = _INVALID_TOOL_NAME_CHARS.sub("_", name).strip("_")[:64]
    return cleaned or "tool"


def required_user_inputs(variables: list[dict]) -> set[str]:
    """Return the user_input variables a connection must set: required, with no default."""
    return {
        variable["name"]
        for variable in variables
        if variable.get("input_type") == "user_input"
        and variable.get("required")
        and variable.get("default_value") is None
    }


def _connection_errors(item: dict) -> dict[str, list[str]]:
    """Return a python tool connection's own errors, by field."""
    settings = item.get("settings") or {}
    if item["mode"] == ToolMode.DENY:
        set_fields = [field for field in ("name", "description", "settings") if item.get(field)]
        return {field: ["A denied tool has no connection to configure."] for field in set_fields}

    errors: dict[str, list[str]] = {}
    user_variables = {
        variable["name"]: variable
        for variable in item["python_tool"].declared_variables
        if variable.get("input_type") in _USER_SET_INPUT_TYPES
    }
    unknown = sorted(set(settings) - user_variables.keys())
    if unknown:
        errors.setdefault("settings", []).append(f"Not user-set variables of the tool: {unknown}.")
    missing = sorted(
        name
        for name in required_user_inputs(item["python_tool"].declared_variables)
        if settings.get(name) in (None, "")
    )
    if missing:
        errors.setdefault("settings", []).append(f"Required and not set: {missing}.")
    nested_markers = sorted(
        name
        for name, value in settings.items()
        if not isinstance(value, str) and _holds_secret_marker(value)
    )
    if nested_markers:
        errors.setdefault("settings", []).append(
            f"A secret may only be used in a top-level string setting, not nested in: "
            f"{nested_markers}."
        )
    return errors


def _holds_secret_marker(value) -> bool:
    if isinstance(value, str):
        return _SECRET_MARKER_RE.search(value) is not None
    if isinstance(value, dict):
        return any(_holds_secret_marker(nested) for nested in value.values())
    if isinstance(value, list):
        return any(_holds_secret_marker(nested) for nested in value)
    return False


class SurfaceValidator:
    # NOTE: cross-org rejection for every referenced pk (python_tool/mcp_tool/
    # collection/storage_file and the surface_list/default_surfaces surfaces) is
    # enforced at the serializer layer (OrgScoped/OrgVisible
    # PrimaryKeyRelatedField) — a cross-org pk is rejected there before it ever
    # reaches these validators, so they only enforce what the field layer cannot:
    # duplicate ids and the surface↔owner_agent ownership binding. A surface the row
    # already holds may be owned by an agent the caller cannot view, so a message
    # never names the owner agent.

    @staticmethod
    def _find_duplicate_ids(ids: list) -> list:
        counts = Counter(ids)
        return [pk for pk, count in counts.items() if count > 1]

    @staticmethod
    def validate_python_tools(python_tools_data):
        """Validate a surface's python tool connections.

        A denied connection carries no name, description or settings, and a tool is
        either connected or denied on one surface, never both. An allowed one sets only
        the tool's user_input/mixed variables, sets every required user_input variable
        that has no default, and gets a name the agent sees that no other allowed
        connection of the surface has. A secret marker may appear only in a top-level
        string setting.

        Raises:
            SurfaceValidationError: Errors keyed by the connection's index in the list.
        """
        errors: dict[int, dict[str, list[str]]] = {}
        names_seen: dict[str, int] = {}
        modes_by_tool: dict[int, set[str]] = {}
        for item in python_tools_data:
            modes_by_tool.setdefault(item["python_tool"].pk, set()).add(item["mode"])

        for index, item in enumerate(python_tools_data):
            item_errors = _connection_errors(item)
            if len(modes_by_tool[item["python_tool"].pk]) > 1:
                item_errors.setdefault("mode", []).append(
                    "The surface both connects and denies this tool."
                )
            if item["mode"] == ToolMode.ALLOW:
                agent_name = agent_tool_name(item.get("name") or item["python_tool"].name)
                if agent_name in names_seen:
                    item_errors.setdefault("name", []).append(
                        f"The agent would see the same tool name '{agent_name}' as "
                        f"connection {names_seen[agent_name]}; give the connection its own name."
                    )
                else:
                    names_seen[agent_name] = index
            if item_errors:
                errors[index] = item_errors

        if errors:
            raise SurfaceValidationError(detail={"python_tools": errors})

    @staticmethod
    def validate_mcp_tools(mcp_tools_data):
        ids = [item["mcp_tool"].pk for item in mcp_tools_data]
        duplicates = SurfaceValidator._find_duplicate_ids(ids)

        if duplicates:
            raise SurfaceValidationError(
                detail={"mcp_tools": f"Duplicate mcp_tool ids: {sorted(duplicates)}"}
            )

    @staticmethod
    def validate_storage_items(storage_items_data):
        ids = [item["storage_file"].pk for item in storage_items_data]
        duplicates = SurfaceValidator._find_duplicate_ids(ids)

        if duplicates:
            raise SurfaceValidationError(
                detail={"storage_items": f"Duplicate storage_file ids: {sorted(duplicates)}"}
            )

    @staticmethod
    def validate_storage_items_org(storage_items_data, org_id):
        mismatched = [
            item["storage_file"].pk
            for item in storage_items_data
            if item["storage_file"].org_id != org_id
        ]
        if mismatched:
            raise SurfaceValidationError(
                detail={
                    "storage_items": f"StorageFile ids {mismatched} do not belong to organization {org_id}"
                }
            )

    @staticmethod
    def validate_knowledge(knowledge_data):
        ids = [item["collection"].pk for item in knowledge_data]
        duplicates = SurfaceValidator._find_duplicate_ids(ids)

        if duplicates:
            raise SurfaceValidationError(
                detail={"knowledge": f"Duplicate collection ids: {sorted(duplicates)}"}
            )

        collection_ids = list(dict.fromkeys(ids))
        rag_type_rows = BaseRagType.objects.filter(
            source_collection_id__in=collection_ids
        ).values_list("source_collection_id", "rag_type")

        rag_types_by_collection: dict[int, set[str]] = {}

        for collection_id, rag_type in rag_type_rows:
            rag_types_by_collection.setdefault(collection_id, set()).add(rag_type)

        for item in knowledge_data:
            SurfaceValidator._validate_knowledge_item_configs(item, rag_types_by_collection)

    @staticmethod
    def _validate_knowledge_item_configs(item, rag_types_by_collection: dict[int, set[str]]):
        collection = item["collection"]
        rag_types = rag_types_by_collection.get(collection.pk, set())

        naive_config = item.get("naive_search_config")
        graph_basic_config = item.get("graph_basic_search_config")
        graph_local_config = item.get("graph_local_search_config")
        graph_global_config = item.get("graph_global_search_config")
        graph_drift_config = item.get("graph_drift_search_config")

        if naive_config is not None and BaseRagType.RagType.NAIVE not in rag_types:
            raise SurfaceValidationError(
                detail={
                    "knowledge": (
                        f"Collection {collection.pk} does not have a naive RAG type; "
                        "naive_search_config is not allowed."
                    )
                }
            )

        if graph_basic_config is not None and BaseRagType.RagType.GRAPH not in rag_types:
            raise SurfaceValidationError(
                detail={
                    "knowledge": (
                        f"Collection {collection.pk} does not have a graph RAG type; "
                        "graph_basic_search_config is not allowed."
                    )
                }
            )

        if graph_local_config is not None and BaseRagType.RagType.GRAPH not in rag_types:
            raise SurfaceValidationError(
                detail={
                    "knowledge": (
                        f"Collection {collection.pk} does not have a graph RAG type; "
                        "graph_local_search_config is not allowed."
                    )
                }
            )

        if graph_global_config is not None and BaseRagType.RagType.GRAPH not in rag_types:
            raise SurfaceValidationError(
                detail={
                    "knowledge": (
                        f"Collection {collection.pk} does not have a graph RAG type; "
                        "graph_global_search_config is not allowed."
                    )
                }
            )

        if graph_drift_config is not None and BaseRagType.RagType.GRAPH not in rag_types:
            raise SurfaceValidationError(
                detail={
                    "knowledge": (
                        f"Collection {collection.pk} does not have a graph RAG type; "
                        "graph_drift_search_config is not allowed."
                    )
                }
            )

    @staticmethod
    def validate_agent_default_surfaces(items, agent_definition):
        """Validate surfaces attached to an AgentDefinition via `default_surfaces`.

        `agent_definition=None` is the create case (the instance doesn't exist
        yet), so only shared surfaces (`owner_agent=None`) may be attached.
        """

        duplicates = SurfaceValidator._find_duplicate_ids(
            [(item["surface"].pk, item["place"]) for item in items]
        )

        if duplicates:
            raise SurfaceValidationError(
                detail={
                    "default_surfaces": [
                        f"Surface {surface_id} is listed more than once for place '{place}'."
                        for surface_id, place in sorted(duplicates)
                    ]
                }
            )

        errors = []

        for item in items:
            surface = item["surface"]

            if surface.owner_agent_id is not None and (
                agent_definition is None or surface.owner_agent_id != agent_definition.pk
            ):
                errors.append(
                    f"Surface {surface.pk} is owned by another agent "
                    f"and cannot be attached to this agent definition."
                )

        if errors:
            raise SurfaceValidationError(detail={"default_surfaces": errors})

    @staticmethod
    def validate_task_node_surfaces(surfaces, agent_definition):
        """Validate surfaces attached to a TaskNode via `surface_list`.

        A surface owned by an agent may only be attached to a task node whose
        `agent_definition` matches that owner. A node with `agent_definition=None`
        may only attach shared surfaces (`owner_agent=None`).
        """

        ids = [s.pk for s in surfaces]
        duplicates = SurfaceValidator._find_duplicate_ids(ids)

        if duplicates:
            raise SurfaceValidationError(
                detail={"surface_list": f"Duplicate surface ids: {sorted(duplicates)}"}
            )

        errors = []

        for surface in surfaces:
            if surface.owner_agent_id is not None and (
                agent_definition is None or surface.owner_agent_id != agent_definition.pk
            ):
                errors.append(
                    f"Surface {surface.pk} is owned by another agent "
                    f"and cannot be attached to this task node."
                )

        if errors:
            raise SurfaceValidationError(detail={"surface_list": errors})

    @staticmethod
    def validate_agent_node_surfaces(surfaces, agent_definition):
        """Validate surfaces attached to an AgentNode via `surface_list`.

        A surface owned by an agent may only be attached to an agent node whose
        `agent_definition` matches that owner. A node with `agent_definition=None`
        may only attach shared surfaces (`owner_agent=None`).
        """

        ids = [s.pk for s in surfaces]
        duplicates = SurfaceValidator._find_duplicate_ids(ids)

        if duplicates:
            raise SurfaceValidationError(
                detail={"surface_list": f"Duplicate surface ids: {sorted(duplicates)}"}
            )

        errors = []

        for surface in surfaces:
            if surface.owner_agent_id is not None and (
                agent_definition is None or surface.owner_agent_id != agent_definition.pk
            ):
                errors.append(
                    f"Surface {surface.pk} is owned by another agent "
                    f"and cannot be attached to this agent node."
                )

        if errors:
            raise SurfaceValidationError(detail={"surface_list": errors})
