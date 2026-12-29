"""Save an example as an ordinary flow of the active organization.

The example's stored envelope is rewritten to the caller's choices and run through the
standard import, so the copy gets the import's agents, tools, environments, permission
checks and run-refusal check. Nothing config-like is created: AI models and collections
are bound to rows the organization already has.
"""

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass

from django.db import transaction
from rest_framework.exceptions import NotFound
from tables.import_export.default_model_choices import SOURCE_DEFAULT_LLM_CONFIG_KEY
from tables.import_export.enums import EntityType, NodeType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.registry import entity_registry
from tables.import_export.schemas import ImportSettings
from tables.import_export.services.import_service import ImportService
from tables.models import Graph
from tables.models.label_models import Label
from tables.services.example_flows.catalog import (
    Example,
    KnowledgeSlot,
    agent_slot_key,
    cdt_slot_key,
    knowledge_slot_key,
)
from tables.services.example_flows.usable_choices import (
    index_candidates_by_slot,
    usable_default_llm_config_ids,
    usable_llm_config_ids,
)
from tables.services.trigger_nodes import trigger_node_access
from tables.services.webhook_trigger_service import find_available_path

# The model choice that runs a slot on the organization's default of its role; the value
# the app's AI model picker uses for "Use Default".
USE_DEFAULT_CHOICE = "use-default"


@dataclass(frozen=True)
class SavedExample:
    flow_id: int
    # The import may suffix the requested name to keep it unique.
    name: str
    needs_environment_build: bool


def save_example_as_flow(
    example: Example, data: dict, *, org_id: int, user, effective_permissions
) -> SavedExample:
    """Import a copy of `example` into `org_id`, bound to the caller's choices.

    Checks run in the Contract's order: `flows: use` for an example with trigger nodes,
    before any id is resolved; then every id inside `org_id`; then the import's own
    checks; then every knowledge node of the new flow. Nothing is written on a failure.

    Args:
        data: The validated save body: `name`, `label_ids`, `llm_config` (when some LLM
            slot has no entry in `llm_overrides`), `llm_overrides` and `knowledge`.

    Raises:
        FlowWithTriggerNodesRequiresUsePermissionError (403): The example has trigger
            nodes and the role lacks `flows: use`.
        NotFound (404): An AI model, default, collection, index or label is not found in
            `org_id` or not usable for its slot, or the import did not bind a knowledge
            node to its chosen index.
        PermissionDenied (403): The import's check that the role may create what the
            example needs.
    """
    with transaction.atomic():
        if example.requirements.has_trigger_nodes:
            trigger_node_access.assert_may_recreate(effective_permissions)
        model_choices = _resolve_model_choices(example, data, org_id)
        knowledge_choices = _resolve_knowledge_choices(
            example.requirements.knowledge_slots, data.get("knowledge", {}), org_id
        )
        labels = _resolve_labels(data.get("label_ids", []), org_id)

        envelope = _rewritten_envelope(
            example, data["name"], model_choices, knowledge_choices, org_id
        )
        id_mapper, _ = ImportService(entity_registry).import_data(
            envelope,
            EntityType.GRAPH,
            settings=ImportSettings(),
            org_id=org_id,
            user=user,
            effective_permissions=effective_permissions,
            id_mapper=_identity_id_mapper(model_choices),
        )
        graph = Graph.objects.get(
            pk=id_mapper.get(EntityType.GRAPH, envelope[EntityType.GRAPH][0]["id"])
        )
        _assert_knowledge_bound(graph, example.requirements.knowledge_slots, knowledge_choices)
        graph.labels.set(labels)

    return SavedExample(
        flow_id=graph.pk,
        name=graph.name,
        needs_environment_build=_created_environment_with_libraries(envelope, id_mapper),
    )


def _resolve_model_choices(example: Example, data: dict, org_id: int) -> dict[str, int | str]:
    """Return each LLM slot's choice (its override, else the shared one), checked usable."""
    slots = example.requirements.llm_slots
    if not slots:
        return {}
    overrides = data.get("llm_overrides", {})
    # The shared choice is read only for a slot without an override: when every slot has
    # one, the body may leave it out, and a given one is not checked.
    choices = {
        slot.key: overrides[slot.key] if slot.key in overrides else data["llm_config"]
        for slot in slots
    }

    usable_ids = set(usable_llm_config_ids(org_id))
    for config_id in set(choices.values()) - {USE_DEFAULT_CHOICE}:
        if config_id not in usable_ids:
            raise NotFound(f"AI model {config_id} is not a usable AI model of this organization.")
    if USE_DEFAULT_CHOICE in choices.values():
        defaults = usable_default_llm_config_ids(org_id)
        for slot in slots:
            if choices[slot.key] == USE_DEFAULT_CHOICE and defaults[slot.kind] is None:
                raise NotFound(f"'{slot.label}' has no usable default AI model to use.")
    return choices


def _resolve_knowledge_choices(
    slots: tuple[KnowledgeSlot, ...], knowledge: dict, org_id: int
) -> dict[str, dict]:
    """Return each knowledge slot's chosen index as its usable candidate (with the collection name)."""
    candidates_by_slot = index_candidates_by_slot(slots, org_id)
    choices = {}
    for slot in slots:
        chosen = knowledge[slot.key]
        candidate = next(
            (
                candidate
                for candidate in candidates_by_slot[slot.key]
                if candidate["collection_id"] == chosen["collection_id"]
                and candidate["rag_id"] == chosen["rag_id"]
            ),
            None,
        )
        if candidate is None:
            raise NotFound(
                f"'{slot.label}' needs a collection of this organization with a completed "
                "index of its type."
            )
        choices[slot.key] = candidate
    return choices


def _resolve_labels(label_ids: list[int], org_id: int) -> list[Label]:
    unique_ids = set(label_ids)
    labels = list(Label.objects.filter(org_id=org_id, scope=Label.Scope.FLOW, id__in=unique_ids))
    if len(labels) != len(unique_ids):
        raise NotFound("A label is not one of this organization's flow labels.")
    return labels


def _rewritten_envelope(
    example: Example,
    name: str,
    model_choices: dict[str, int | str],
    knowledge_choices: dict[str, dict],
    org_id: int,
) -> dict:
    envelope = deepcopy(example.envelope)
    flow = envelope[EntityType.GRAPH][0]
    flow["name"] = name
    for agent in envelope.get(EntityType.AGENT_DEFINITION, []):
        choice = model_choices.get(agent_slot_key(agent["id"]))
        if choice is not None:
            _apply_model_choice(agent, "llm_config", choice)
    for node in flow.get("nodes", []):
        node_type = node.get("node_type")
        if node_type == NodeType.CLASSIFICATION_DECISION_TABLE_NODE:
            _apply_model_choice(node, "default_llm_config", model_choices[cdt_slot_key(node)])
            # A prompt without its own model runs on its node's model.
            for prompt in node.get("prompt_configs", []):
                prompt["llm_config"] = None
        elif node_type == NodeType.KNOWLEDGE_NODE:
            candidate = knowledge_choices[knowledge_slot_key(node)]
            # The import relinks a collection by id and name.
            node["source_collection"] = candidate["collection_id"]
            node["source_collection_name"] = candidate["collection_name"]
            node["rag_id"] = candidate["rag_id"]
    for trigger in envelope.get(EntityType.WEBHOOK_TRIGGER, []):
        # Otherwise the import attaches the flow to the trigger already on that path.
        trigger["path"] = find_available_path(trigger["path"], org_id)
    return envelope


def _apply_model_choice(entry: dict, config_field: str, choice: int | str) -> None:
    """Set an agent's or CDT node's model from `choice`.

    The fallback is cleared, since the file's configs are never imported, and the carried
    source default is removed, so the import keeps the flag as set here.
    """
    use_default = choice == USE_DEFAULT_CHOICE
    entry["use_default_llm_config"] = use_default
    entry[config_field] = None if use_default else choice
    entry["fallback_llm_config"] = None
    entry.pop(SOURCE_DEFAULT_LLM_CONFIG_KEY, None)


def _identity_id_mapper(model_choices: dict[str, int | str]) -> IDMapper:
    """Map each chosen AI model to itself, as graph versioning does, so the import binds it.

    Collections are never mapped: a mapped collection makes the import remap `rag_id`
    as an index the file carried, and lose it.
    """
    id_mapper = IDMapper()
    for config_id in set(model_choices.values()) - {USE_DEFAULT_CHOICE}:
        id_mapper.map(EntityType.LLM_CONFIG, config_id, config_id, was_created=False)
    return id_mapper


def _assert_knowledge_bound(
    graph: Graph,
    slots: tuple[KnowledgeSlot, ...],
    knowledge_choices: dict[str, dict],
) -> None:
    """Refuse a flow whose knowledge nodes are not all bound to their chosen index.

    The import drops a link it cannot resolve without an error. It only keeps or drops a
    link, never moves one, so comparing the bindings as a multiset is enough.

    Raises:
        NotFound: A link was dropped; the caller's transaction then rolls back.
    """
    expected = Counter(
        (
            knowledge_choices[slot.key]["collection_id"],
            slot.rag_type,
            knowledge_choices[slot.key]["rag_id"],
        )
        for slot in slots
    )
    bound = Counter(
        graph.knowledge_node_list.values_list("source_collection_id", "rag_type", "rag_id")
    )
    if bound == expected:
        return
    # No sandbox cleanup: this is reachable only if the chosen collection is binned during the save.
    raise NotFound("A chosen collection is no longer available.")


def _created_environment_with_libraries(envelope: dict, id_mapper: IDMapper) -> bool:
    """Whether the import created, not reused, a virtual environment that installs libraries."""
    return any(
        entry.get("libs")
        and id_mapper.has_mapping(EntityType.VENV, entry["id"])
        and id_mapper.was_created(EntityType.VENV, entry["id"])
        for entry in envelope.get(EntityType.VENV, [])
    )
