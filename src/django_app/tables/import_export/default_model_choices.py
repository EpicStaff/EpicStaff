"""Carry "Use Default" across organizations through an export file.

An agent or a Classification Decision Table node with `use_default_llm_config` on runs
on its organization's current default of its role. The organization the file is imported
into may have no such default, so an org-scoped export also writes, under
`SOURCE_DEFAULT_LLM_CONFIG_KEY`, the file-local id of the `LLM_CONFIG` entry that was the
source organization's default when the file was written. Before an import writes anything,
`resolve_default_model_choices` decides per entry what that key turns into, drops it, and
drops a carried config nothing ends up using.

This module is the only place that interprets the key.
"""

from collections.abc import Callable, Hashable, Iterator
from functools import cache, partial
from typing import NamedTuple

from agents.models import AgentDefinition
from ai_models.default_model_config import UsesDefaultModelConfig
from ai_models.models import DefaultModels
from django.db.models import Exists
from import_export.constants import SOURCE_DEFAULT_LLM_CONFIG_KEY
from import_export.enums import EntityType

from tables.models import ClassificationDecisionTableNode, Graph
from tables.node_types import NodeType

_DEFAULT_MODEL_ROLES = (
    AgentDefinition.default_model_role,
    ClassificationDecisionTableNode.default_model_role,
)


def source_default_llm_config_id(instance: UsesDefaultModelConfig, *, org_id: int) -> int | None:
    """Return the id of the default config an export carries for `instance`, or None.

    None, without a query, while the entity's flag is off; otherwise one query, and None
    when the organization has no default of the entity's role.

    Args:
        org_id: The organization the entity belongs to (`agent.org_id`,
            `node.graph.org_id`), never the exporting caller's: the default an entity
            runs on is its own organization's.
    """
    if not instance.use_default_llm_config:
        return None
    return (
        DefaultModels.objects.filter(org_id=org_id)
        .values_list(instance.default_model_role, flat=True)
        .first()
    )


def flow_cdt_source_default_llm_config_id(graph: Graph) -> int | None:
    """Return the id of the CDT default an export carries for `graph`'s nodes, or None.

    One query for the whole flow: the flow organization's Classification Decision Table
    default, read only when at least one of the flow's CDT nodes uses it.
    """
    flagged_nodes = graph.classification_decision_table_node_list.filter(
        use_default_llm_config=True
    )
    return (
        DefaultModels.objects.filter(org_id=graph.org_id)
        .filter(Exists(flagged_nodes))
        .values_list(ClassificationDecisionTableNode.default_model_role, flat=True)
        .first()
    )


def resolve_default_model_choices(export_data: dict, *, organization_id: int | None) -> dict:
    """Return the bundle with every `SOURCE_DEFAULT_LLM_CONFIG_KEY` resolved and dropped.

    For an entry whose `use_default_llm_config` is on:

    - the target organization has a default of the entry's role: the flag stays on;
    - it has none and the key names an `LLM_CONFIG` entry of the file: the flag goes off
      and the entry's own config field takes that file id, so the import maps it to the
      config it creates or reuses, exactly as for any own config;
    - it has none and nothing is carried: the flag stays on, so the entity runs with no
      model, as it did at the source, and takes up a default the organization sets later.

    The key is only ever resolved through the file's own `LLM_CONFIG` ids, never as a
    database id: a value that is not one of them counts as nothing carried. An entry with
    the flag off just loses the key.

    A default in the recycle bin counts as none.

    A carried `LLM_CONFIG` entry that no field of the resolved file references (see
    `_referenced_llm_config_ids`) is removed, so the import neither creates it nor needs
    CREATE on LLM configs for it; so are the `LLM_MODEL`, `LLM_CONFIG_TAG` and
    `LLM_MODEL_TAG` entries only it pulled in. An `LLM_CONFIG` entry no key names is
    never removed. Runs before the import's transaction and reuse lookups, which then see
    the resolved entries.

    Reads the file defensively, so the import preview can resolve a file that has not
    passed the import's shape checks.

    Registered as an import pre-transform (`register_import_pre_transform`).

    Args:
        organization_id: The organization imported into. None means no organization
            defaults.

    Returns:
        `export_data` itself when no entry carries the key. Otherwise a resolved copy
        that shares every list and entry it does not change with `export_data`, which is
        never modified. Costs one query when a flagged entry carries the id of one of the
        file's own LLM configs and `organization_id` is set, none otherwise.
    """
    resolution = _resolve(export_data, organization_id)
    if resolution is None:
        return export_data
    return _without_llm_configs(resolution.data, resolution.unused_carried_config_ids)


def unused_carried_llm_config_ids(export_data: dict, org_id: int | None) -> set[int]:
    """Return the file ids of the carried `LLM_CONFIG` entries an import into `org_id` drops.

    The same decision `resolve_default_model_choices` makes, for the import preview: it
    lists the file's configs by position, so it skips these instead of removing them.
    """
    resolution = _resolve(export_data, org_id)
    return set() if resolution is None else resolution.unused_carried_config_ids


class _Resolution(NamedTuple):
    # The file with the key resolved and dropped; no entry removed yet.
    data: dict
    unused_carried_config_ids: set[int]


def _resolve(export_data: dict, org_id: int | None) -> _Resolution | None:
    """Resolve the key in every entry; None when no entry carries it."""
    file_llm_config_ids = {
        entry["id"]
        for entry in _dict_items(export_data.get(EntityType.LLM_CONFIG))
        if _is_int(entry.get("id"))
    }
    carried_config_ids = set()
    carrier_count = 0

    @cache
    def target_defaults() -> dict:
        if org_id is None:
            return {}
        return (
            DefaultModels.objects.filter(org_id=org_id)
            .values(*(f"{role}__active" for role in _DEFAULT_MODEL_ROLES))
            .first()
            or {}
        )

    def resolved_entry(model: type[UsesDefaultModelConfig], entry: dict) -> dict:
        nonlocal carrier_count
        if SOURCE_DEFAULT_LLM_CONFIG_KEY not in entry:
            return entry
        carrier_count += 1
        resolved = {
            key: value for key, value in entry.items() if key != SOURCE_DEFAULT_LLM_CONFIG_KEY
        }
        carried_id = entry[SOURCE_DEFAULT_LLM_CONFIG_KEY]
        if not (_is_int(carried_id) and carried_id in file_llm_config_ids):
            return resolved
        carried_config_ids.add(carried_id)
        if _uses_default(entry) and not target_defaults().get(
            f"{model.default_model_role}__active"
        ):
            resolved["use_default_llm_config"] = False
            resolved[model.default_model_config_field] = carried_id
        return resolved

    resolved_data = _with_default_model_entries_mapped(export_data, resolved_entry)
    if carrier_count == 0:
        return None
    return _Resolution(
        data=resolved_data,
        unused_carried_config_ids=carried_config_ids - _referenced_llm_config_ids(resolved_data),
    )


def _with_default_model_entries_mapped(
    export_data: dict, transform: Callable[[type[UsesDefaultModelConfig], dict], dict]
) -> dict:
    """Return `export_data` with `transform` applied to every entry that can use a default.

    `transform` returns the entry itself to keep it. Only the lists and flow entries
    holding a changed entry are copied; everything else is shared with `export_data`.
    """
    mapped_data = dict(export_data)
    for entity_type, model in (
        (EntityType.AGENT_DEFINITION, AgentDefinition),
        (EntityType.CLASSIFICATION_DECISION_TABLE_NODE, ClassificationDecisionTableNode),
    ):
        if entity_type in export_data:
            mapped_data[entity_type] = _mapped_items(
                export_data[entity_type], partial(transform, model)
            )

    def flow_node(node: dict) -> dict:
        if node.get("node_type") != NodeType.CLASSIFICATION_DECISION_TABLE_NODE:
            return node
        return transform(ClassificationDecisionTableNode, node)

    def flow(graph: dict) -> dict:
        nodes = graph.get("nodes")
        mapped_nodes = _mapped_items(nodes, flow_node)
        return graph if mapped_nodes is nodes else {**graph, "nodes": mapped_nodes}

    if EntityType.GRAPH in export_data:
        mapped_data[EntityType.GRAPH] = _mapped_items(export_data[EntityType.GRAPH], flow)
    return mapped_data


def _mapped_items(items, transform: Callable[[dict], dict]):
    """Return `items` itself when `transform` keeps every object of it, else a mapped copy."""
    if not isinstance(items, list):
        return items
    mapped = [transform(item) if isinstance(item, dict) else item for item in items]
    if all(new_item is item for new_item, item in zip(mapped, items, strict=True)):
        return items
    return mapped


def _referenced_llm_config_ids(export_data: dict) -> set:
    """Return every value the file uses as an `LLM_CONFIG` file id.

    The fields the import strategies map through `EntityType.LLM_CONFIG`. A field added
    there must be added here, or a carried default only it uses is dropped. Node fields
    are read on every node, whatever its type, so a mislabelled node keeps its config.
    """
    references = []
    for agent in _dict_items(export_data.get(EntityType.AGENT_DEFINITION)):
        references += [agent.get("llm_config"), agent.get("fallback_llm_config")]
    for decision_config in _dict_items(export_data.get(EntityType.DECISION_CONFIG)):
        references.append(decision_config.get("llm_config"))
    for collection in _dict_items(export_data.get(EntityType.SOURCE_COLLECTION)):
        references += [
            graph_rag.get("llm") for graph_rag in _dict_items(collection.get("graph_rags"))
        ]
    for node in _nodes(export_data):
        references += [node.get("default_llm_config"), node.get("fallback_llm_config")]
        references += [
            prompt.get("llm_config") for prompt in _dict_items(node.get("prompt_configs"))
        ]
    # Kept under Python equality, as the importer's IDMapper looks them up: 5.0 keeps 5.
    return {
        reference
        for reference in references
        if reference is not None and isinstance(reference, Hashable)
    }


def _without_llm_configs(export_data: dict, config_ids: set[int]) -> dict:
    """Return `export_data` without the `config_ids` configs and the entries only they use."""
    if not config_ids:
        return export_data
    pruned_data = dict(export_data)
    removed_configs = _remove_entries(pruned_data, EntityType.LLM_CONFIG, config_ids)
    kept_configs = _dict_items(pruned_data.get(EntityType.LLM_CONFIG))
    removed_models = _remove_entries(
        pruned_data,
        EntityType.LLM_MODEL,
        _field_values(removed_configs, "model") - _field_values(kept_configs, "model"),
    )
    _remove_entries(
        pruned_data,
        EntityType.LLM_CONFIG_TAG,
        _list_field_values(removed_configs, "tags") - _list_field_values(kept_configs, "tags"),
    )
    kept_models = _dict_items(pruned_data.get(EntityType.LLM_MODEL))
    _remove_entries(
        pruned_data,
        EntityType.LLM_MODEL_TAG,
        _list_field_values(removed_models, "tags") - _list_field_values(kept_models, "tags"),
    )
    return pruned_data


def _remove_entries(export_data: dict, entity_type: EntityType, entry_ids: set) -> list[dict]:
    """Replace `entity_type`'s list with one without the `entry_ids` entries; return those."""
    entries = export_data.get(entity_type)
    if not entry_ids or not isinstance(entries, list):
        return []
    kept, removed = [], []
    for entry in entries:
        is_removed = isinstance(entry, dict) and _hashable_id(entry) in entry_ids
        (removed if is_removed else kept).append(entry)
    if removed:
        export_data[entity_type] = kept
    return removed


def _hashable_id(entry: dict) -> Hashable:
    entry_id = entry.get("id")
    return entry_id if isinstance(entry_id, Hashable) else None


def _field_values(entries: list[dict], field: str) -> set:
    return {
        entry[field]
        for entry in entries
        if entry.get(field) is not None and isinstance(entry[field], Hashable)
    }


def _list_field_values(entries: list[dict], field: str) -> set:
    return {
        value
        for entry in entries
        if isinstance(entry.get(field), list)
        for value in entry[field]
        if value is not None and isinstance(value, Hashable)
    }


def _nodes(export_data: dict) -> Iterator[dict]:
    for graph in _dict_items(export_data.get(EntityType.GRAPH)):
        yield from _dict_items(graph.get("nodes"))
    for node_type in NodeType:
        yield from _dict_items(export_data.get(node_type))


def _dict_items(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _uses_default(entry: dict) -> bool:
    # Only a real boolean counts: an export always writes one, and a hand-edited value
    # the serializer would still read as true keeps the unchanged path.
    return entry.get("use_default_llm_config") is True


def _is_int(value) -> bool:
    return type(value) is int
