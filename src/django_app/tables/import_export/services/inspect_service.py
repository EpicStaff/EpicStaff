from collections.abc import Callable, Hashable
from functools import partial

from tables.import_export.constants import MAIN_ENTITY_KEY
from tables.import_export.default_model_choices import unused_carried_llm_config_ids
from tables.import_export.enums import EntityType
from tables.import_export.preparation import leave_out_skipped_entities
from tables.import_export.registry import entity_registry
from tables.import_export.secret_names import (
    PYTHON_CODE_FIELDS,
    code_secret_names,
    declared_secret_names,
)
from tables.services.secrets.secret_resolver import extract_secret_marker_names

_META_KEYS = frozenset({MAIN_ENTITY_KEY, "version"})


def _file_id(entry: dict) -> int | None:
    # The review dialog matches nodes by integer id only; a hand-made file with
    # string or bool ids must not produce an id that never matches.
    file_id = entry.get("id")
    return file_id if type(file_id) is int else None


def _project_python_code_tools(entities: list, data: dict) -> list:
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
                "use_storage": entry.get("use_storage"),
                "secret_names": declared_secret_names(entry),
            }
        )
    return items


def _project_mcp_tools(entities: list, data: dict) -> list:
    items = []
    for entry in entities:
        if not isinstance(entry, dict):
            continue
        items.append(
            {
                "kind": "mcp_tool",
                "name": entry.get("name"),
                "transport": entry.get("transport"),
            }
        )
    return items


def _has_code(value) -> bool:
    return value is not None and str(value).strip() != ""


def _text(entry: dict, key: str) -> str:
    value = entry.get(key)
    return "" if value is None else str(value)


# A config's names come from the untrusted file; the dialog types them as text.
def _optional_text(value) -> str | None:
    return None if value is None else str(value)


# Every decision-table expression crew runs as Python; the file is untrusted, so a
# malformed shape is skipped, never raised on.
def _project_expressions(condition_groups) -> list:
    if not isinstance(condition_groups, list):
        return []
    labelled_values = []
    for group in condition_groups:
        if not isinstance(group, dict):
            continue
        group_label = f'Group "{_text(group, "group_name")}"'
        labelled_values.append((f"{group_label}: expression", group.get("expression")))
        labelled_values.append((f"{group_label}: manipulation", group.get("manipulation")))
        conditions = group.get("conditions")
        for condition in conditions if isinstance(conditions, list) else []:
            if isinstance(condition, dict):
                labelled_values.append(
                    (
                        f'{group_label}, condition "{_text(condition, "condition_name")}"',
                        condition.get("condition"),
                    )
                )
        # Crew pastes each field name into the code it runs, so the raw name is shown
        # in the code, never only in the label.
        for field_key, label, separator in (
            ("field_expressions", "field expression", " "),
            ("field_manipulations", "field manipulation", " = "),
        ):
            fields = group.get(field_key)
            if isinstance(fields, dict):
                labelled_values.extend(
                    (f"{group_label}: {label}", f"{name}{separator}{value}")
                    for name, value in fields.items()
                    if _has_code(value)
                )
    return [
        {"label": label, "code": str(value)} for label, value in labelled_values if _has_code(value)
    ]


def _project_flow_nodes(graphs: list, data: dict) -> list:
    items = []
    for graph in graphs:
        if not isinstance(graph, dict):
            continue
        flow_name = graph.get("name")

        nodes = graph.get("nodes")
        for node in nodes if isinstance(nodes, list) else []:
            if not isinstance(node, dict):
                continue
            code_fields = {key: node[key] for key in PYTHON_CODE_FIELDS if node.get(key)}
            # Projected from any node carrying condition groups, whatever its
            # node_type says: a misspelled type must not hide code.
            expressions = _project_expressions(node.get("condition_groups"))
            if not code_fields and not expressions:
                continue
            item = {
                "kind": "flow_node",
                "flow_name": flow_name,
                "node_id": _file_id(node),
                "node_name": node.get("node_name"),
                "node_type": node.get("node_type"),
                # Names only, per code field: which secrets each code would read.
                "secret_names": {
                    field: code_secret_names(python_code)
                    for field, python_code in code_fields.items()
                },
            }
            item.update(code_fields)
            if expressions:
                item["expressions"] = expressions
            items.append(item)

    return items


# A model config sends its requests, with the org secrets its headers and connection
# name, to wherever the file says; the importer must see both before the first run.
def _project_model_configs(
    kind: str, model_entity_type: EntityType, configs: list, data: dict
) -> list:
    model_entries = data.get(model_entity_type)
    # Resolve the config's model exactly as the importer's IDMapper does: by the raw file
    # id under Python equality (True == 1, 5.0 == 5), the first entry with an id winning.
    # Any other rule lets a crafted file show one model and import another.
    models_by_id = {}
    for model in model_entries if isinstance(model_entries, list) else []:
        if isinstance(model, dict) and "id" in model and isinstance(model["id"], Hashable):
            models_by_id.setdefault(model["id"], model)
    items = []
    # file_index counts every entry, skipped ones too: the review dialog matches its
    # rows to the file by position, and most configs are filtered out here.
    for file_index, config in enumerate(configs):
        if not isinstance(config, dict):
            continue
        model_id = config.get("model")
        model = models_by_id.get(model_id, {}) if isinstance(model_id, Hashable) else {}
        model_name = model.get("name")
        # LiteLLM may use a model name holding a URL as the request URL (see _routed_destination).
        model_is_url = isinstance(model_name, str) and "://" in model_name
        raw_connection = config.get("connection")
        connection = (
            {key: str(value) for key, value in raw_connection.items() if _has_code(value)}
            if isinstance(raw_connection, dict)
            else {}
        )
        secret_names = sorted(
            extract_secret_marker_names(config.get("extra_headers"))
            | extract_secret_marker_names(raw_connection)
        )
        # A config with nothing to show must not open the review dialog on every import.
        if not connection and not secret_names and not model_is_url:
            continue
        items.append(
            {
                "kind": kind,
                "file_index": file_index,
                "name": _optional_text(config.get("custom_name")),
                "provider_name": _optional_text(model.get("provider_name")),
                "model_name": _optional_text(model_name),
                "model_is_url": model_is_url,
                "connection": connection,
                "secret_names": secret_names,
            }
        )
    return items


ReviewProjector = Callable[[list, dict], list]
"""Turns a file's entries of one entity type into review items: `(entities, data) -> items`.

`entities` is untrusted: a projector skips a malformed entry, never raises on it.
"""

_PROJECTORS: dict[str, ReviewProjector] = {
    EntityType.PYTHON_CODE_TOOL: _project_python_code_tools,
    EntityType.MCP_TOOL: _project_mcp_tools,
    EntityType.GRAPH: _project_flow_nodes,
    EntityType.LLM_CONFIG: partial(_project_model_configs, "llm_config", EntityType.LLM_MODEL),
    EntityType.EMBEDDING_CONFIG: partial(
        _project_model_configs, "embedding_config", EntityType.EMBEDDING_MODEL
    ),
}


def register_review_projector(entity_type: str, projector: ReviewProjector) -> None:
    """Make the import review list what `projector` finds in the file's `entity_type` entries.

    For an app whose entities are imported by a strategy registered from its own `ready()`.
    """
    _PROJECTORS[entity_type] = projector


def _without_dropped_llm_configs(data: dict, org_id: int | None) -> dict:
    """Return `data` with each carried default config the import into `org_id` drops blanked.

    Nothing is created from such a config, so it has nothing to review. It is replaced
    by None rather than removed: `file_index` counts every entry, so the configs after
    it keep their position in the file.
    """
    dropped_ids = unused_carried_llm_config_ids(data, org_id)
    if not dropped_ids:
        return data
    return {
        **data,
        EntityType.LLM_CONFIG: [
            None if isinstance(config, dict) and _file_id(config) in dropped_ids else config
            for config in data[EntityType.LLM_CONFIG]
        ],
    }


class InspectService:
    def inspect(self, data: dict, org_id: int | None = None) -> dict:
        """List what the importer must review before importing `data` into `org_id`.

        Reviews the file as the import into `org_id` would read it: a carried default
        config the import drops is not listed (see `resolve_default_model_choices`),
        nor is an unsupported entry or one of a type whose feature is switched off (see
        `leave_out_skipped_entities`).
        """
        data = _without_dropped_llm_configs(data, org_id)
        data, _ = leave_out_skipped_entities(data, entity_registry)
        review_items = []
        for key, entities in data.items():
            if key in _META_KEYS or not isinstance(entities, list):
                continue
            projector = _PROJECTORS.get(key)
            if projector is None:
                continue
            review_items.extend(projector(entities, data))
        return {"review_items": review_items}
