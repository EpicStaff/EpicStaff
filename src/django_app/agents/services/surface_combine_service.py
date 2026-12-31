from __future__ import annotations

from collections.abc import Mapping, Sequence

from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from tables.services.machine_file_access.rows import resolved_storage_items_shown_to
from tools.models import PythonCodeTool

from agents.exceptions import SurfaceValidationError
from agents.models.surface_models import ToolMode
from agents.validators.surface_validator import agent_tool_name

_TOOL_MODE_PRECEDENCE: dict[str, int] = {
    ToolMode.DENY: 2,
    ToolMode.ALLOW: 1,
}


class SurfaceCombineService:
    @staticmethod
    def combine(surfaces: list[dict]) -> dict:
        return {
            "instructions": SurfaceCombineService._combine_instructions(surfaces),
            "python_tools": SurfaceCombineService.combine_python_tools(surfaces),
            "mcp_tools": SurfaceCombineService._combine_tools(surfaces, "mcp_tools", "mcp_tool"),
            # Each surface's file rows stay its own: a surface is resolved alone before
            # the surfaces merge (`resolve_surfaces`).
            "storage_items_by_surface": [surface.get("storage_items", []) for surface in surfaces],
            "knowledge": SurfaceCombineService._combine_knowledge(surfaces),
        }

    @staticmethod
    def combine_shown_to(
        surfaces: list[dict],
        resolver: EntityPermissionResolver,
        *,
        hidden_storage_items_by_surface: Sequence[Sequence[Mapping]] = (),
    ) -> dict:
        """Combine the surfaces as a reader is shown them.

        `storage_items` holds what the surfaces give together on each file a row of them
        names (`resolved_storage_items_shown_to`), in the shape of a surface's rows.

        Args:
            hidden_storage_items_by_surface: The storage rows of more surfaces combined
                with these that the reader may not see: they count in the values, add
                no item, and are never named.
        """
        combined = SurfaceCombineService.combine(surfaces)
        storage_items_by_surface = combined.pop("storage_items_by_surface")
        return {
            **combined,
            "storage_items": resolved_storage_items_shown_to(
                storage_items_by_surface,
                resolver,
                hidden_storage_items_by_surface=hidden_storage_items_by_surface,
            ),
        }

    @staticmethod
    def _combine_instructions(surfaces: list[dict]) -> str:
        parts = [s["instructions"] for s in surfaces if s.get("instructions", "").strip()]
        return "\n\n".join(parts)

    @staticmethod
    def _combine_tools(surfaces: list[dict], list_key: str, id_key: str) -> list[dict]:
        best: dict[int, str] = {}

        for surface in surfaces:
            for entry in surface.get(list_key, []):
                tool_id = entry[id_key]
                mode = entry["mode"]
                current = best.get(tool_id)

                if current is None or _TOOL_MODE_PRECEDENCE.get(
                    mode, 0
                ) > _TOOL_MODE_PRECEDENCE.get(current, 0):
                    best[tool_id] = mode

        return [{id_key: tool_id, "mode": mode} for tool_id, mode in best.items()]

    @staticmethod
    def combine_python_tools(surfaces: list[dict]) -> list[dict]:
        """Merge the surfaces' python tool connections.

        A tool denied by any surface loses every connection and is listed once as
        denied. The allowed connections are all kept, except that equal ones (same
        tool, name, description and settings) are listed once, so a tool connected the
        same way by two surfaces is not a conflict.

        Raises:
            SurfaceValidationError: Two different connections give the agent the same
                tool name.
        """
        entries = [
            (surface, entry) for surface in surfaces for entry in surface.get("python_tools", [])
        ]
        denied_tool_ids = {
            entry["python_tool"] for _, entry in entries if entry["mode"] == ToolMode.DENY
        }
        allowed = [
            (surface, _connection(entry))
            for surface, entry in entries
            if entry["mode"] == ToolMode.ALLOW and entry["python_tool"] not in denied_tool_ids
        ]
        tool_names = (
            dict(
                PythonCodeTool.objects.filter(
                    pk__in={connection["python_tool"] for _, connection in allowed}
                ).values_list("pk", "name")
            )
            if allowed
            else {}
        )

        by_agent_name: dict[str, tuple[dict, dict]] = {}
        for surface, connection in allowed:
            agent_name = agent_tool_name(
                connection["name"] or tool_names.get(connection["python_tool"], "")
            )
            seen = by_agent_name.get(agent_name)
            if seen is None:
                by_agent_name[agent_name] = (surface, connection)
            elif seen[1] != connection:
                raise SurfaceValidationError(
                    detail={
                        "python_tools": (
                            f"Tools in {_surface_label(seen[0])} and {_surface_label(surface)} "
                            f"both reach the agent as '{agent_name}'; rename one of the connections."
                        )
                    }
                )

        return [connection for _, connection in by_agent_name.values()] + [
            _connection({"python_tool": tool_id, "mode": ToolMode.DENY})
            for tool_id in sorted(denied_tool_ids)
        ]

    @staticmethod
    def _combine_knowledge(surfaces: list[dict]) -> list[dict]:
        seen: dict[int, dict] = {}

        for surface in surfaces:
            for entry in surface.get("knowledge", []):
                collection_id = entry["collection"]
                incoming_config = {
                    "naive_search_config": entry.get("naive_search_config"),
                    "graph_basic_search_config": entry.get("graph_basic_search_config"),
                    "graph_local_search_config": entry.get("graph_local_search_config"),
                    "graph_global_search_config": entry.get("graph_global_search_config"),
                    "graph_drift_search_config": entry.get("graph_drift_search_config"),
                }

                if collection_id not in seen:
                    seen[collection_id] = {
                        "collection": collection_id,
                        **incoming_config,
                    }
                    continue

                existing_config = {
                    "naive_search_config": seen[collection_id].get("naive_search_config"),
                    "graph_basic_search_config": seen[collection_id].get(
                        "graph_basic_search_config"
                    ),
                    "graph_local_search_config": seen[collection_id].get(
                        "graph_local_search_config"
                    ),
                    "graph_global_search_config": seen[collection_id].get(
                        "graph_global_search_config"
                    ),
                    "graph_drift_search_config": seen[collection_id].get(
                        "graph_drift_search_config"
                    ),
                }

                if incoming_config != existing_config:
                    raise SurfaceValidationError(
                        detail=f"Collection {collection_id} appears with conflicting RAG configs across surfaces."
                    )

        return list(seen.values())


def _connection(entry: dict) -> dict:
    return {
        "python_tool": entry["python_tool"],
        "mode": entry["mode"],
        "name": entry.get("name") or "",
        "description": entry.get("description") or "",
        "settings": entry.get("settings") or {},
    }


# Marks a surface dict whose name the caller may not read; see `_with_name_withheld`.
_NAME_WITHHELD = "_name_withheld"


def _with_name_withheld(surface: dict) -> dict:
    """The surface, still combined, but named in a refusal only as "another surface"."""
    return {**surface, _NAME_WITHHELD: True}


def _surface_label(surface: dict) -> str:
    if surface.get(_NAME_WITHHELD):
        return "another surface"
    name = surface.get("name")
    return f"surface '{name}'" if name else "the node's own surface"
