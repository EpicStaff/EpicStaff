"""The checks and the repairs the import runs on agent and surface entries before it writes.

Called from `AgentDefinitionStrategy` and `SurfaceStrategy` (`shape_errors`, `prepare`).
"""

import json
from collections import Counter
from copy import deepcopy

from import_export.enums import EntityType
from import_export.utils import exported_nodes
from loguru import logger
from rest_framework.exceptions import ValidationError

from agents.import_export.constants import (
    MAX_BORROWED_SURFACE_COPIES,
    MAX_BORROWED_SURFACE_COPY_BYTES,
    OWNED_SURFACE_ENTRIES_KEY,
)
from agents.models import SurfacePlace, ToolMode


def surface_tool_errors(export_data: dict) -> list[str]:
    """List the Surface entries whose tool lists the import cannot store.

    No serializer covers them: tool rows are bulk-created without model
    validation, so a mode outside ToolMode would be stored (or fail as a 500),
    and a tool listed twice would give the lookup two (id, mode) pairs against
    the one row stored -- never matching again.
    """
    tool_id_fields = {
        EntityType.PYTHON_CODE_TOOL: "python_tool_id",
        EntityType.MCP_TOOL: "mcp_tool_id",
    }
    errors = []
    for entry in export_data.get(EntityType.SURFACE, []):
        entry_id = entry.get("id")
        tools = entry.get("tools", {})
        if not isinstance(tools, dict):
            errors.append(f"Surface {entry_id}: tools must be an object.")
            continue
        for entity_type, id_field in tool_id_fields.items():
            tool_entries = tools.get(entity_type, [])
            if not isinstance(tool_entries, list):
                errors.append(f"Surface {entry_id}: {entity_type} tools must be a list.")
                continue
            seen_tool_ids = set()
            for tool_entry in tool_entries:
                if (
                    not isinstance(tool_entry, dict)
                    or not _is_int(tool_entry.get(id_field))
                    or tool_entry.get("mode") not in ToolMode.values
                ):
                    errors.append(
                        f"Surface {entry_id}: each {entity_type} tool needs an integer "
                        f"{id_field} and a mode of {sorted(ToolMode.values)}."
                    )
                    continue
                if tool_entry[id_field] in seen_tool_ids:
                    errors.append(
                        f"Surface {entry_id}: {entity_type} tool {tool_entry[id_field]} "
                        "is listed more than once."
                    )
                seen_tool_ids.add(tool_entry[id_field])
    return errors


def agent_surface_errors(export_data: dict) -> list[str]:
    """List the AgentDefinition entries the import cannot place surfaces for.

    An export always writes `owned_surfaces` and `default_surfaces` as lists and
    llm configs as ids; a null list or a malformed value would fail mid-import
    as a 500.
    """
    errors = []
    for entry in export_data.get(EntityType.AGENT_DEFINITION, []):
        agent_id = entry.get("id")
        if not _is_int(agent_id):
            continue
        label = f"AgentDefinition {agent_id}"
        for llm_config_field in ("llm_config", "fallback_llm_config"):
            llm_config_id = entry.get(llm_config_field)
            if llm_config_id is not None and not _is_int(llm_config_id):
                errors.append(f"{label}: {llm_config_field} must be an integer id or null.")

        owned_surface_ids = entry.get("owned_surfaces", [])
        if not isinstance(owned_surface_ids, list) or not all(
            _is_int(surface_id) for surface_id in owned_surface_ids
        ):
            errors.append(f"{label}: owned_surfaces must be a list of integer ids.")

        default_rows = entry.get("default_surfaces", [])
        if not isinstance(default_rows, list) or not all(
            isinstance(row, dict)
            and _is_int(row.get("surface_id"))
            and row.get("place") in SurfacePlace.values
            for row in default_rows
        ):
            errors.append(
                f"{label}: default_surfaces must be a list of objects with an integer "
                f"surface_id and a place of {sorted(SurfacePlace.values)}."
            )
    return errors


def _surface_owner_ids(agent_entries: list[dict]) -> dict[int, int]:
    """Map each owned surface id to its owner's id.

    A surface listed by several agents belongs to the first, as in
    nest_owned_surface_entries.
    """
    owner_by_surface_id = {}
    for agent_entry in agent_entries:
        for surface_id in agent_entry.get("owned_surfaces", []):
            owner_by_surface_id.setdefault(surface_id, agent_entry["id"])
    return owner_by_surface_id


def copy_borrowed_owned_surfaces(export_data: dict) -> dict:
    """Return the bundle with every borrowed owned surface replaced by the borrower's copy.

    A surface owned by agent A is borrowed when the file points at it on behalf
    of another agent B: a row of B's `default_surfaces`, or the `surface_list` of
    an AgentNode or TaskNode whose `agent_definition` is B. The agents API
    rejects that state, and an owned surface is deleted together with its
    owner. Release 1.3.2 nonetheless wrote it when it re-imported an agent that
    owns surfaces as a renamed copy, so exports of those databases carry it.

    B gets its own copy of the Surface entry, owned by B, under an id no
    surface reference in the file uses -- one copy per (B, surface) pair, shared
    by all of B's references. That matches what an import creates for an agent
    otherwise: its owned surfaces are always fresh rows of its own. A surface
    with no Surface entry in the file is left alone. Expects the AgentDefinition
    and Surface entries to be well-formed.

    Returns:
        `export_data` itself when nothing is borrowed, otherwise a repaired copy.

    Raises:
        ValidationError: The copies would pass MAX_BORROWED_SURFACE_COPIES or
            MAX_BORROWED_SURFACE_COPY_BYTES.
    """
    agent_entries = export_data.get(EntityType.AGENT_DEFINITION, [])
    owner_by_surface_id = _surface_owner_ids(agent_entries)
    surface_entry_by_id = {entry["id"]: entry for entry in export_data.get(EntityType.SURFACE, [])}

    def is_borrowed(borrower_id: int, surface_id: object) -> bool:
        owner_id = owner_by_surface_id.get(surface_id) if _is_int(surface_id) else None
        return (
            owner_id is not None and owner_id != borrower_id and surface_id in surface_entry_by_id
        )

    agent_ids = {agent_entry["id"] for agent_entry in agent_entries}
    referenced_surface_ids = set()
    borrows = set()
    for agent_entry in agent_entries:
        for row in agent_entry.get("default_surfaces", []):
            referenced_surface_ids.add(row["surface_id"])
            if is_borrowed(agent_entry["id"], row["surface_id"]):
                borrows.add((agent_entry["id"], row["surface_id"]))
    for node_entry in _surface_listing_node_entries(export_data):
        borrower_id = node_entry.get("agent_definition")
        for surface_id in node_entry["surface_list"]:
            if _is_int(surface_id):
                referenced_surface_ids.add(surface_id)
            if (
                _is_int(borrower_id)
                and borrower_id in agent_ids
                and is_borrowed(borrower_id, surface_id)
            ):
                borrows.add((borrower_id, surface_id))
    if not borrows:
        return export_data
    copy_limit_errors = _borrowed_copy_limit_errors(borrows, surface_entry_by_id)
    if copy_limit_errors:
        raise ValidationError({"detail": copy_limit_errors})

    repaired_data = deepcopy(export_data)
    repaired_agent_by_id = {
        agent_entry["id"]: agent_entry for agent_entry in repaired_data[EntityType.AGENT_DEFINITION]
    }
    last_used_surface_id = max(
        {*surface_entry_by_id, *owner_by_surface_id, *referenced_surface_ids}
    )
    copy_id_by_borrow = {}
    for borrower_id, surface_id in sorted(borrows):
        last_used_surface_id += 1
        copy_id_by_borrow[(borrower_id, surface_id)] = last_used_surface_id
        repaired_data[EntityType.SURFACE].append(
            {**deepcopy(surface_entry_by_id[surface_id]), "id": last_used_surface_id}
        )
        borrower = repaired_agent_by_id[borrower_id]
        borrower["owned_surfaces"] = [*borrower.get("owned_surfaces", []), last_used_surface_id]
        logger.warning(
            "Import: AgentDefinition {} uses surface {}, which AgentDefinition {} owns; "
            "it gets its own copy as surface {}.",
            borrower_id,
            surface_id,
            owner_by_surface_id[surface_id],
            last_used_surface_id,
        )

    for agent_entry in repaired_data[EntityType.AGENT_DEFINITION]:
        for row in agent_entry.get("default_surfaces", []):
            row["surface_id"] = copy_id_by_borrow.get(
                (agent_entry["id"], row["surface_id"]), row["surface_id"]
            )
    for node_entry in _surface_listing_node_entries(repaired_data):
        borrower_id = node_entry.get("agent_definition")
        if not _is_int(borrower_id):
            continue
        node_entry["surface_list"] = [
            copy_id_by_borrow.get((borrower_id, surface_id), surface_id)
            if _is_int(surface_id)
            else surface_id
            for surface_id in node_entry["surface_list"]
        ]
    return repaired_data


def _borrowed_copy_limit_errors(
    borrows: set[tuple[int, int]], surface_entry_by_id: dict[int, dict]
) -> list[str]:
    """List the copy bounds the (borrower id, surface id) pairs would pass."""
    errors = []
    if len(borrows) > MAX_BORROWED_SURFACE_COPIES:
        errors.append(
            f"The file needs {len(borrows)} surface copies for agents that use a surface "
            f"another agent owns; the limit is {MAX_BORROWED_SURFACE_COPIES}."
        )
    copy_count_by_surface_id = Counter(surface_id for _, surface_id in borrows)
    copy_size = sum(
        _utf8_json_size(surface_entry_by_id[surface_id]) * copy_count
        for surface_id, copy_count in copy_count_by_surface_id.items()
    )
    if copy_size > MAX_BORROWED_SURFACE_COPY_BYTES:
        errors.append(
            f"The surface copies for agents that use a surface another agent owns would "
            f"take {copy_size} bytes; the limit is {MAX_BORROWED_SURFACE_COPY_BYTES} bytes."
        )
    return errors


def _utf8_json_size(entry: dict) -> int:
    # surrogatepass: json.loads lets a lone surrogate ("\ud800") through, and strict
    # UTF-8 encoding would raise on it.
    return len(json.dumps(entry, ensure_ascii=False).encode("utf-8", "surrogatepass"))


_SURFACE_LISTING_NODE_TYPES = (EntityType.AGENT_NODE, EntityType.TASK_NODE)


def _surface_listing_node_entries(export_data: dict) -> list[dict]:
    """Return the bundle's AgentNode and TaskNode entries that list surfaces.

    Expects the bundle's shape to be checked (see `preparation._shape_errors`). A
    `surface_list` is not part of that check, so a node whose list is malformed is
    skipped here and left to the node strategies.
    """
    return [
        node_entry
        for node_type, node_entry in exported_nodes(export_data)
        if node_type in _SURFACE_LISTING_NODE_TYPES
        and isinstance(node_entry.get("surface_list"), list)
    ]


def _is_int(value) -> bool:
    """Return whether `value` is an integer and not a bool."""
    return type(value) is int


def nest_owned_surface_entries(export_data: dict) -> dict:
    """Return a copy of `export_data` with owned surfaces moved under their agent.

    Each AgentDefinition entry gets `OWNED_SURFACE_ENTRIES_KEY`: the Surface
    entries its `owned_surfaces` ids point at, which are removed from the
    top-level Surface list. Owned surfaces are then matched and created
    together with their agent, so an owned surface is never reused as a shared
    one or as another agent's. Ids without a Surface entry are dropped, and a
    surface listed by several agents goes to the first. Surfaces no agent owns
    stay top-level. The input is not modified; any value of the key in the file
    is overwritten.

    Raises:
        ValidationError: Two AgentDefinition entries share an id. An export never
            writes one twice, and which entry's owned surfaces win would be
            arbitrary.
    """
    agent_entries = export_data.get(EntityType.AGENT_DEFINITION, [])
    if not agent_entries:
        return export_data

    id_counts = Counter(agent_entry.get("id") for agent_entry in agent_entries)
    duplicate_ids = sorted(
        (agent_id for agent_id, count in id_counts.items() if count > 1), key=str
    )
    if duplicate_ids:
        raise ValidationError(
            {"detail": f"Import file lists AgentDefinition ids more than once: {duplicate_ids}."}
        )

    surface_entries_by_id = {
        entry["id"]: entry for entry in export_data.get(EntityType.SURFACE, [])
    }

    nested_agent_entries = []
    for agent_entry in agent_entries:
        owned_entries = [
            surface_entries_by_id.pop(surface_id)
            for surface_id in agent_entry.get("owned_surfaces", [])
            if surface_id in surface_entries_by_id
        ]
        nested_agent_entries.append({**agent_entry, OWNED_SURFACE_ENTRIES_KEY: owned_entries})

    nested_data = {**export_data, EntityType.AGENT_DEFINITION: nested_agent_entries}
    if EntityType.SURFACE in export_data:
        nested_data[EntityType.SURFACE] = list(surface_entries_by_id.values())
    return nested_data
