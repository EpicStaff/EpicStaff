"""The boundary steps both import services run before they write anything."""

from rest_framework.exceptions import ValidationError
from src.shared.models import InvalidInputTypeError

from import_export.constants import (
    SECRET_NAMES_KEY,
    SOURCE_DEFAULT_LLM_CONFIG_KEY,
    UNSUPPORTED_ENTITY_TYPES,
)
from import_export.enums import EntityType, ImportSkipReason
from import_export.hooks import run_import_exclusions, run_import_pre_transforms
from import_export.registry import EntityRegistry, entity_registry
from import_export.utils import import_values
from import_export.version_conversions.base import VersionConverter
from import_export.version_conversions.exceptions import UnsupportedImportVersionError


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


def prepare_import_data(export_data: dict, *, organization_id: int | None) -> dict:
    """Validate an import bundle and return it ready for the import services.

    The one boundary step ImportService and PartialImportService share, run
    before their transaction opens, so a rejected file writes nothing. The shape
    check runs again (see `_shape_errors`), then every strategy's `after_conversion`
    shape checks, whose errors are refused together; then every strategy's `prepare`,
    in import order (`EntityRegistry.strategies`). The input is not modified.

    Args:
        organization_id: The organization the bundle is imported into.

    Raises:
        ValidationError: The bundle is malformed (see `_shape_errors`), a strategy's
            shape check refuses it, or a strategy's `prepare` cannot repair it.
    """
    _raise_shape_errors(export_data)
    errors = [
        error
        for strategy in entity_registry.strategies()
        for error in strategy.shape_errors(export_data, stage="after_conversion")
    ]
    if errors:
        raise ValidationError({"detail": errors})
    for strategy in entity_registry.strategies():
        export_data = strategy.prepare(export_data, organization_id=organization_id)
    return export_data


def leave_out_entries_not_imported(
    export_data: dict, registry: EntityRegistry, *, organization_id: int | None
) -> tuple[dict, list[dict]]:
    """Split off every entry an import into `organization_id` does not take.

    Runs the owner apps' pre-transforms, `leave_out_skipped_entities`, then the owner apps'
    exclusions. Both import services run it on the prepared bundle. What tells, outside an
    import, what an import would do runs it on a file that only passed the version and
    shape checks. The input is not modified.

    Returns:
        The bundle to import, and the entries the last two steps left out, as
        `leave_out_skipped_entities` returns them.
    """
    export_data = run_import_pre_transforms(export_data, organization_id=organization_id)
    export_data, skipped = leave_out_skipped_entities(export_data, registry)
    export_data, excluded = run_import_exclusions(export_data)
    return export_data, [*skipped, *excluded]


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
            skipped.extend(skipped_entries(entity_type, entries, ImportSkipReason.UNSUPPORTED))
            continue
        if not registry.is_enabled(entity_type):
            skipped.extend(skipped_entries(entity_type, entries, ImportSkipReason.DISABLED))
            continue
        if entity_type == EntityType.GRAPH:
            entries, skipped_nodes = _without_unsupported_nodes(entries)
            skipped.extend(skipped_nodes)
        kept[entity_type] = entries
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
                skipped.extend(skipped_entries(node_type, [node], ImportSkipReason.UNSUPPORTED))
            else:
                kept_nodes.append(node)
        if len(kept_nodes) == len(nodes):
            kept_graphs.append(graph_entry)
        else:
            kept_graphs.append({**graph_entry, "nodes": kept_nodes})
    return kept_graphs, skipped


def skipped_entries(entity_type: str, entries: list[dict], reason: ImportSkipReason) -> list[dict]:
    """Return what an import reports for `entries` it leaves out, as `leave_out_skipped_entities` does."""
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
# Read before the transaction opens (the secrets:USE guard), so a value of another
# shape is refused here rather than taken for no names.
_STRING_LIST_FIELDS = (SECRET_NAMES_KEY,)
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
    shape the module-level field rules name (null allowed for all but the lists and
    `_STRING_LIST_FIELDS`).
    The strategy of each entity type the file holds adds its own `before_conversion`
    checks, listed after that type's list errors. Other fields are left to the import
    serializers. Past `_MAX_SHAPE_ERRORS`, the rest are counted in one closing line.
    """
    errors = []
    entries: list[tuple[str, dict]] = []
    for entity_type in EntityType:
        if entity_type not in export_data:
            continue
        for label, entry in _object_list_items(entity_type, export_data[entity_type], errors):
            label = shape_error_label(label, entry)
            entries.append((label, entry))
            # Only a flow holds nodes; no export nests them anywhere else.
            if entity_type == EntityType.GRAPH and "nodes" in entry:
                entries.extend(
                    (shape_error_label(node_label, node), node)
                    for node_label, node in _object_list_items(
                        f"{label} nodes", entry["nodes"], errors
                    )
                )
        if entity_registry.has_strategy(entity_type):
            errors.extend(
                entity_registry.get_strategy(entity_type).shape_errors(
                    export_data, stage="before_conversion"
                )
            )

    for label, entry in entries:
        errors.extend(_field_errors(label, entry))
        for field_name in _NESTED_OBJECT_LIST_FIELDS:
            if field_name in entry:
                for item_label, item in _object_list_items(
                    f"{label} {field_name}", entry[field_name], errors
                ):
                    errors.extend(_field_errors(shape_error_label(item_label, item), item))
        for field_name in _NESTED_OBJECT_FIELDS:
            value = entry.get(field_name)
            if isinstance(value, dict):
                errors.extend(_field_errors(f"{label} {field_name}", value))

    if len(errors) > _MAX_SHAPE_ERRORS:
        hidden_count = len(errors) - _MAX_SHAPE_ERRORS
        return [*errors[:_MAX_SHAPE_ERRORS], f"...and {hidden_count} more."]
    return errors


def shape_error_label(label: str, entry: dict) -> str:
    """Name an entry in a shape error: `label`, followed by the entry's id when it is an integer."""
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
    for field_name in _STRING_LIST_FIELDS:
        if field_name in entry and not _is_string_list(entry[field_name]):
            errors.append(f"{label}: {field_name} must be a list of strings.")
    if "labels" in entry:
        label_ids = entry["labels"]
        if not isinstance(label_ids, list) or not all(_is_int(label_id) for label_id in label_ids):
            errors.append(f"{label}: labels must be a list of whole numbers.")
    return errors


def _is_string_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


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


def _is_int(value) -> bool:
    """Return whether `value` is an integer and not a bool."""
    return type(value) is int


def lookup_entry_errors(
    entity_type: EntityType,
    entry: dict,
    serializer_class,
    field_names,
    *,
    looked_up_entry: dict | None = None,
) -> list[str]:
    """List why the reuse lookup cannot take `entry`: no integer id, or a rejected value.

    For a strategy's `after_conversion` shape check. A rejected value is one
    `serializer_class`, the entity's import serializer, refuses for one of `field_names`,
    the fields the reuse lookup compares: the lookup compares them as create_entity would
    store them, so such a value is a 400 here rather than a failure mid-import.

    Args:
        looked_up_entry: The entry as the strategy normalises it before its lookup and
            create, when it does; `entry` itself otherwise.
    """
    errors = []
    label = lookup_entry_label(entity_type, entry)
    if not _is_int(entry.get("id")):
        errors.append(f"{label}: id must be an integer.")
    try:
        import_values(
            serializer_class, entry if looked_up_entry is None else looked_up_entry, field_names
        )
    except ValidationError as error:
        errors.append(f"{label}: {field_messages(error.detail)}")
    return errors


def lookup_entry_label(entity_type: EntityType, entry: dict) -> str:
    """Name the entry by its name, which the user knows; its id is only the export file's."""
    name = entry.get("name")
    if isinstance(name, str) and name.strip():
        return f"{entity_type} '{name.strip()}'"
    return f"{entity_type} {entry.get('id')}"


def field_messages(errors_by_field: dict) -> str:
    """Render a serializer's errors as one line: each field with its messages."""
    return "; ".join(
        f"{field_name}: {' '.join(str(message) for message in messages)}"
        for field_name, messages in errors_by_field.items()
    )
