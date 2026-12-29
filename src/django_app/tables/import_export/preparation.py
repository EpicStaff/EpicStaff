"""The boundary steps both import services run before they write anything."""

import json
from collections import Counter
from copy import deepcopy

from agents.models import SurfacePlace, ToolMode
from ai_models.models import Provider
from loguru import logger
from rest_framework.exceptions import ValidationError
from src.shared.models import InvalidInputTypeError

from tables.import_export.constants import (
    DEPENDENCY_ORDER,
    MAX_BORROWED_SURFACE_COPIES,
    MAX_BORROWED_SURFACE_COPY_BYTES,
    MAX_IMPORTED_LABELS,
    UNSUPPORTED_ENTITY_TYPES,
)
from tables.import_export.default_model_choices import SOURCE_DEFAULT_LLM_CONFIG_KEY
from tables.import_export.enums import EntityType, ImportSkipReason
from tables.import_export.registry import EntityRegistry
from tables.import_export.serializers.agent_definition import AgentDefinitionImportSerializer
from tables.import_export.serializers.mcp_tools import McpToolImportSerializer
from tables.import_export.serializers.python_tools import (
    PythonCodeImportSerializer,
    PythonCodeToolImportSerializer,
)
from tables.import_export.serializers.surface import SurfaceImportSerializer
from tables.import_export.strategies.agent_definition import (
    COMPARED_FIELDS as AGENT_COMPARED_FIELDS,
)
from tables.import_export.strategies.agent_definition import normalize_legacy_agent_entry
from tables.import_export.strategies.mcp_tools import COMPARED_FIELDS as MCP_COMPARED_FIELDS
from tables.import_export.strategies.python_tools import (
    COMPARED_FIELDS as PYTHON_TOOL_COMPARED_FIELDS,
)
from tables.import_export.utils import (
    exported_nodes,
    import_values,
    nest_owned_surface_entries,
)
from tables.import_export.version_conversions.base import VersionConverter
from tables.import_export.version_conversions.exceptions import UnsupportedImportVersionError
from tables.models.label_models import MAX_LABEL_DEPTH, Label

_CONFIG_TYPE_BY_MODEL_TYPE = {
    EntityType.LLM_MODEL: EntityType.LLM_CONFIG,
    EntityType.EMBEDDING_MODEL: EntityType.EMBEDDING_CONFIG,
}


def convert_to_current_version(export_data: dict) -> dict:
    """Bring an uploaded export file, full or partial, to IMPORT_VERSION.

    The version conversions trust the file's shape, so it is checked first (see
    `_shape_errors`); the version before that, because a newer release may write
    another shape. Keys that name no entity type, such as types whose models were
    deleted, are never read. Runs before anything is written.

    Raises:
        ValidationError: The version is not a whole number, is below 1 or newer
            than this release reads, or has no conversion path; the file is
            malformed; or a version 1 tool names an input_type no release knows.
    """
    try:
        VersionConverter.supported_version(export_data)
        _raise_shape_errors(export_data)
        return VersionConverter.convert(export_data)
    except (UnsupportedImportVersionError, InvalidInputTypeError) as error:
        raise ValidationError(str(error)) from error


def prepare_import_data(export_data: dict) -> dict:
    """Validate an import bundle and return it ready for the import services.

    The one boundary step ImportService and PartialImportService share, run
    before their transaction opens, so a rejected file writes nothing.

    An agent that borrows another agent's owned surface is given its own copy
    first (see `_copy_borrowed_owned_surfaces`). The input is not modified.

    Raises:
        ValidationError: The bundle is malformed (see `_shape_errors`), a
            Surface, tool or AgentDefinition entry is invalid, AgentDefinition
            ids repeat, it has more than MAX_IMPORTED_LABELS labels or nests them
            deeper than MAX_LABEL_DEPTH, or the borrowed-surface copies would pass
            MAX_BORROWED_SURFACE_COPIES or MAX_BORROWED_SURFACE_COPY_BYTES.
    """
    _raise_shape_errors(export_data)
    errors = [
        *_label_tree_errors(export_data),
        *_lookup_value_errors(export_data),
        *_surface_tool_errors(export_data),
        *_agent_surface_errors(export_data),
    ]
    if errors:
        raise ValidationError({"detail": errors})
    return nest_owned_surface_entries(_copy_borrowed_owned_surfaces(export_data))


def leave_out_skipped_entities(
    export_data: dict, registry: EntityRegistry
) -> tuple[dict, list[dict]]:
    """Split off the entries no import creates: unsupported types and switched-off ones.

    Run by both import services on the prepared bundle, so no import path creates
    them, and by the import review (`InspectService`), so it lists none of them; the
    rest of the file imports as usual. Two kinds are left out:

    - the CrewAI-era types (`UNSUPPORTED_ENTITY_TYPES`), as top-level entries and as a
      flow's nodes. A flow's other fields stay; the edges of a left-out node are
      dropped later, with the nodes that were imported, as their endpoint has no
      mapping;
    - the types whose feature is switched off (the voice configs, see
      `EntityRegistry.is_enabled`).

    Nothing in an export refers to either kind except the flow's own edges, so leaving
    one out breaks no other entry. The input is not modified.

    Returns:
        The bundle without those entries, and one
        `{"entity_type", "entity_id", "name", "reason"}` per entry left out, in file
        order. `name` is the entry's `custom_name`, else its `name`, else its `role` (an
        Agent), else its `node_name`, else None; `reason` is an `ImportSkipReason`.
    """
    kept = {}
    skipped = []
    for entity_type, entries in export_data.items():
        if entity_type in UNSUPPORTED_ENTITY_TYPES:
            skipped.extend(_skipped_entries(entity_type, entries, ImportSkipReason.UNSUPPORTED))
            continue
        if not registry.is_enabled(entity_type):
            skipped.extend(_skipped_entries(entity_type, entries, ImportSkipReason.DISABLED))
            continue
        if entity_type == EntityType.GRAPH:
            entries, skipped_nodes = _without_unsupported_nodes(entries)
            skipped.extend(skipped_nodes)
        kept[entity_type] = entries
    return kept, skipped


def leave_out_models_of_missing_providers(export_data: dict) -> tuple[dict, list[dict]]:
    """Split off the LLM and embedding models whose provider has no row here, and their configs.

    Run by both import services on the prepared bundle, before anything is written. Not
    part of `leave_out_skipped_entities`: the import review lists the file's configs by
    position, which removing entries would shift. What refers to a left-out config is
    imported without one. The input is not modified. Costs one query, none when the file
    has no models.

    Returns:
        The bundle without those entries, and one skipped entry per entry left out, as
        `leave_out_skipped_entities` returns them plus `provider_name`; a config's is its
        model's, None when the file names none.
    """
    if not any(export_data.get(model_type) for model_type in _CONFIG_TYPE_BY_MODEL_TYPE):
        return export_data, []
    # All names, not only the file's: its text may be one the database refuses (a NUL).
    available_names = set(Provider.objects.values_list("name", flat=True))
    kept = dict(export_data)
    skipped = []

    def leave_out(entity_type: EntityType, entry: dict, provider_name: str | None) -> None:
        [skipped_entry] = _skipped_entries(
            entity_type, [entry], ImportSkipReason.PROVIDER_UNAVAILABLE
        )
        skipped.append({**skipped_entry, "provider_name": provider_name})

    for model_type, config_type in _CONFIG_TYPE_BY_MODEL_TYPE.items():
        kept_models = []
        provider_name_by_model_id = {}
        for model in export_data.get(model_type, []):
            provider_name = model.get("provider_name")
            if isinstance(provider_name, str) and provider_name in available_names:
                kept_models.append(model)
                continue
            provider_name = None if provider_name is None else str(provider_name)
            provider_name_by_model_id[model.get("id")] = provider_name
            leave_out(model_type, model, provider_name)
        # A file that repeats a model id still imports the configs of the model kept.
        for model in kept_models:
            provider_name_by_model_id.pop(model.get("id"), None)
        if model_type in export_data:
            kept[model_type] = kept_models

        if config_type in export_data:
            kept[config_type] = []
            for config in export_data[config_type]:
                # Hashable: the shape check refuses an object or a list as `id` or `model`.
                model_id = config.get("model")
                if model_id in provider_name_by_model_id:
                    leave_out(config_type, config, provider_name_by_model_id[model_id])
                else:
                    kept[config_type].append(config)
    return kept, skipped


def _without_unsupported_nodes(graph_entries: list[dict]) -> tuple[list[dict], list[dict]]:
    """Return the flows without their unsupported nodes, and those nodes as skipped entries.

    A flow with no such node is returned as is, not copied.
    """
    kept_graphs = []
    skipped = []
    for graph_entry in graph_entries:
        nodes = graph_entry.get("nodes", [])
        kept_nodes = []
        for node in nodes:
            node_type = node.get("node_type")
            # The file is untrusted: a node_type that isn't text cannot be an unsupported one.
            if isinstance(node_type, str) and node_type in UNSUPPORTED_ENTITY_TYPES:
                skipped.extend(_skipped_entries(node_type, [node], ImportSkipReason.UNSUPPORTED))
            else:
                kept_nodes.append(node)
        if len(kept_nodes) == len(nodes):
            kept_graphs.append(graph_entry)
        else:
            kept_graphs.append({**graph_entry, "nodes": kept_nodes})
    return kept_graphs, skipped


def _skipped_entries(entity_type: str, entries: list[dict], reason: ImportSkipReason) -> list[dict]:
    return [
        {
            "entity_type": entity_type,
            "entity_id": entry.get("id"),
            "name": _skipped_entry_name(entry),
            "reason": reason,
        }
        for entry in entries
    ]


def _skipped_entry_name(entry: dict) -> str | None:
    # The file is untrusted: a name that isn't text is reported as text.
    name = entry.get("custom_name") or entry.get("name") or entry.get("role")
    name = name or entry.get("node_name")
    return None if name is None else str(name)


# The shape the version conversions and the checks below rely on, by field name,
# wherever the field appears in an entry (a top-level entry or a flow's node) or in
# an object nested one level inside an entry. The conversions read no deeper, so
# nothing deeper is checked: a file nesting these fields in themselves costs no more
# to check than its size.
# Objects and lists of objects nested in an entry: their own fields follow these rules too.
_NESTED_OBJECT_FIELDS = ("python_code", "pre_python_code", "post_python_code")
_NESTED_OBJECT_LIST_FIELDS = (
    "python_code_tool_config_fields",
    "prompt_configs",
    "condition_groups",
)
# Objects whose keys are the user's own, so not walked into (args_schema has rules
# of its own, see `_args_schema_errors`).
_FREE_FORM_OBJECT_FIELDS = ("parameters", "connection", "args_schema", "headers", "extra_headers")
_TEXT_FIELDS = ("node_name", "libraries")
# Used as dictionary keys while converting, so an object or list there would fail.
# The carried default config is held to the same rule by choice: resolving it would
# not fail, but an export only ever writes an id there, so anything else is refused.
_REFERENCE_FIELDS = (
    "id",
    "model",
    "prompt_id",
    "prompt_key",
    "data_type",
    SOURCE_DEFAULT_LLM_CONFIG_KEY,
)
# A 400 lists this many shape errors at most; its body is stored on a TransferJob too.
_MAX_SHAPE_ERRORS = 20


def _raise_shape_errors(export_data: dict) -> None:
    errors = _shape_errors(export_data)
    if errors:
        raise ValidationError({"detail": errors})


def _shape_errors(export_data: dict) -> list[str]:
    """List where the file breaks the shape an export writes.

    Every entity-type key and every flow's `nodes` must hold a list of objects,
    and the fields of each entry, and of the objects nested in it, must have the
    shape the module-level field rules name (null allowed for all but the lists).
    Other fields are left to the import serializers. Past `_MAX_SHAPE_ERRORS`, the
    rest are counted in one closing line.
    """
    errors = []
    entries: list[tuple[str, dict]] = []
    for entity_type in EntityType:
        if entity_type not in export_data:
            continue
        for label, entry in _object_list_items(entity_type, export_data[entity_type], errors):
            label = _entry_label(label, entry)
            entries.append((label, entry))
            if entity_type == EntityType.LABEL:
                errors.extend(_label_field_errors(label, entry))
            # Only a flow holds nodes; no export nests them anywhere else.
            if entity_type == EntityType.GRAPH and "nodes" in entry:
                entries.extend(
                    (_entry_label(node_label, node), node)
                    for node_label, node in _object_list_items(
                        f"{label} nodes", entry["nodes"], errors
                    )
                )

    for label, entry in entries:
        errors.extend(_field_errors(label, entry))
        for field_name in _NESTED_OBJECT_LIST_FIELDS:
            if field_name in entry:
                for item_label, item in _object_list_items(
                    f"{label} {field_name}", entry[field_name], errors
                ):
                    errors.extend(_field_errors(_entry_label(item_label, item), item))
        for field_name in _NESTED_OBJECT_FIELDS:
            value = entry.get(field_name)
            if isinstance(value, dict):
                errors.extend(_field_errors(f"{label} {field_name}", value))

    if len(errors) > _MAX_SHAPE_ERRORS:
        hidden_count = len(errors) - _MAX_SHAPE_ERRORS
        return [*errors[:_MAX_SHAPE_ERRORS], f"...and {hidden_count} more."]
    return errors


def _entry_label(label: str, entry: dict) -> str:
    return f"{label} {entry['id']}" if _is_int(entry.get("id")) else label


def _field_errors(label: str, entry: dict) -> list[str]:
    """List the fields of one object that break the module-level field rules."""
    errors = []
    for field_name in (*_NESTED_OBJECT_FIELDS, *_FREE_FORM_OBJECT_FIELDS):
        value = entry.get(field_name)
        if value is not None and not isinstance(value, dict):
            errors.append(f"{label}: {field_name} must be an object or null.")
    if isinstance(entry.get("args_schema"), dict):
        errors.extend(_args_schema_errors(label, entry["args_schema"]))
    for field_name in _TEXT_FIELDS:
        value = entry.get(field_name)
        if value is not None and not isinstance(value, str):
            errors.append(f"{label}: {field_name} must be a string or null.")
    for field_name in _REFERENCE_FIELDS:
        if isinstance(entry.get(field_name), (dict, list)):
            errors.append(f"{label}: {field_name} must not be an object or a list.")
    if "labels" in entry:
        label_ids = entry["labels"]
        if not isinstance(label_ids, list) or not all(_is_int(label_id) for label_id in label_ids):
            errors.append(f"{label}: labels must be a list of whole numbers.")
    return errors


def _label_field_errors(label: str, entry: dict) -> list[str]:
    """List the fields of one Label entry that its strategy could not look up or store."""
    errors = []
    if not _is_int(entry.get("id")):
        errors.append(f"{label}: id must be an integer.")
    name = entry.get("name")
    max_length = Label._meta.get_field("name").max_length
    # PostgreSQL text cannot hold a NUL character.
    if not isinstance(name, str) or not name.strip() or len(name) > max_length or "\x00" in name:
        errors.append(f"{label}: name must be a string of 1 to {max_length} characters.")
    for field_name in ("scope", "parent"):
        if isinstance(entry.get(field_name), (dict, list)):
            errors.append(f"{label}: {field_name} must not be an object or a list.")
    return errors


def _label_tree_errors(export_data: dict) -> list[str]:
    """Refuse a file with too many labels, or with one nested deeper than allowed.

    Depth is counted the way the import nests labels: in file order, under whatever label
    the parent's id maps to by then, once per LABEL step of DEPENDENCY_ORDER. Repeated ids
    and parent loops in a crafted file therefore count as deep as they would be stored.
    """
    label_entries = export_data.get(EntityType.LABEL, [])
    if len(label_entries) > MAX_IMPORTED_LABELS:
        return [f"The file has {len(label_entries)} labels; the limit is {MAX_IMPORTED_LABELS}."]
    depth_by_id: dict[int, int] = {}
    for _ in range(DEPENDENCY_ORDER.count(EntityType.LABEL)):
        for entry in label_entries:
            depth = depth_by_id.get(entry.get("parent"), 0) + 1
            if depth > MAX_LABEL_DEPTH:
                label = _lookup_entry_label(EntityType.LABEL, entry)
                return [f"{label}: labels can be nested at most {MAX_LABEL_DEPTH} levels deep."]
            depth_by_id[entry["id"]] = depth
    return []


def _args_schema_errors(label: str, args_schema: dict) -> list[str]:
    """List where a version 1 tool's args_schema breaks what its conversion reads.

    The v1 to v2 conversion (`args_schema_to_variables`) reads the top level's
    `required` and `properties`, each property's `input_type`, and in every
    property schema its `type`, the `properties` of an object type and the `items`
    of an array type. Which input_type values exist is that conversion's own
    check.
    """
    prefix = f"{label}: args_schema"
    errors = []
    required = args_schema.get("required", [])
    if not isinstance(required, list) or not all(isinstance(name, str) for name in required):
        errors.append(f"{prefix} required must be a list of strings.")
    # Property schemas still to check; a stack, so deep nesting cannot exhaust
    # the interpreter's recursion limit.
    pending = _property_schemas(prefix, args_schema, errors)
    for property_schema in pending:
        input_type = property_schema.get("input_type")
        if input_type is not None and not isinstance(input_type, str):
            errors.append(f"{prefix} property input_type must be a string.")
    while pending:
        property_schema = pending.pop()
        json_type = property_schema.get("type")
        if isinstance(json_type, list):
            if not all(isinstance(type_name, str) for type_name in json_type):
                errors.append(f"{prefix} property type must be a string or a list of strings.")
                continue
            json_type = next((type_name for type_name in json_type if type_name != "null"), None)
        elif json_type is not None and not isinstance(json_type, str):
            errors.append(f"{prefix} property type must be a string or a list of strings.")
            continue
        if json_type == "object":
            pending.extend(_property_schemas(prefix, property_schema, errors))
        elif json_type == "array":
            items = property_schema.get("items", {})
            if isinstance(items, dict):
                pending.append(items)
            else:
                errors.append(f"{prefix} property items must be an object.")
    return errors


def _property_schemas(prefix: str, schema: dict, errors: list[str]) -> list[dict]:
    """Return the property schemas of `schema`, adding an error when they are malformed."""
    properties = schema.get("properties", {})
    if not isinstance(properties, dict) or not all(
        isinstance(property_schema, dict) for property_schema in properties.values()
    ):
        errors.append(f"{prefix} properties must be an object of objects.")
        return []
    return list(properties.values())


def _object_list_items(label: str, value, errors: list[str]) -> list[tuple[str, dict]]:
    """Return the labelled objects of `value`, adding an error when it is not a list of objects."""
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        errors.append(f"{label} must be a list of objects.")
        return []
    return [(label, item) for item in value]


def _surface_tool_errors(export_data: dict) -> list[str]:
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


def _agent_surface_errors(export_data: dict) -> list[str]:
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


def _copy_borrowed_owned_surfaces(export_data: dict) -> dict:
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

    Expects the bundle's shape to be checked (see `_shape_errors`). A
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


# The values each reuse lookup compares, validated by the strategy's import
# serializer: the lookup compares them as create_entity would store them, so a
# value the serializer rejects is a 400 here rather than a failure mid-import.
_LOOKUP_FIELDS = {
    EntityType.PYTHON_CODE_TOOL: (
        PythonCodeToolImportSerializer,
        ("name", *PYTHON_TOOL_COMPARED_FIELDS),
    ),
    EntityType.MCP_TOOL: (McpToolImportSerializer, ("name", *MCP_COMPARED_FIELDS)),
    EntityType.SURFACE: (SurfaceImportSerializer, ("name", "instructions")),
    EntityType.AGENT_DEFINITION: (
        AgentDefinitionImportSerializer,
        ("name", *AGENT_COMPARED_FIELDS),
    ),
}


def _lookup_value_errors(export_data: dict) -> list[str]:
    """List malformed entries: no integer id, or a rejected value.

    A rejected value is one the entity's import serializer refuses for a field
    the reuse lookup compares.
    """
    errors = []
    for entity_type, (serializer_class, field_names) in _LOOKUP_FIELDS.items():
        for entry in export_data.get(entity_type, []):
            label = _lookup_entry_label(entity_type, entry)
            if not _is_int(entry.get("id")):
                errors.append(f"{label}: id must be an integer.")
            looked_up_entry = entry
            if entity_type == EntityType.AGENT_DEFINITION:
                # Older exports carry nulls and out-of-range limits that the
                # strategy normalises before its lookup and create.
                looked_up_entry = deepcopy(entry)
                normalize_legacy_agent_entry(looked_up_entry)
            try:
                import_values(serializer_class, looked_up_entry, field_names)
            except ValidationError as error:
                errors.append(f"{label}: {_field_messages(error.detail)}")
            if entity_type == EntityType.PYTHON_CODE_TOOL:
                python_code = PythonCodeImportSerializer(data=entry.get("python_code"))
                if not python_code.is_valid():
                    errors.append(f"{label} python_code: {_field_messages(python_code.errors)}")
    return errors


def _lookup_entry_label(entity_type: EntityType, entry: dict) -> str:
    """Name the entry by its name, which the user knows; its id is only the export file's."""
    name = entry.get("name")
    if isinstance(name, str) and name.strip():
        return f"{entity_type} '{name.strip()}'"
    return f"{entity_type} {entry.get('id')}"


def _field_messages(errors_by_field: dict) -> str:
    return "; ".join(
        f"{field_name}: {' '.join(str(message) for message in messages)}"
        for field_name, messages in errors_by_field.items()
    )
