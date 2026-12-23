"""Shared sync logic for a Classification Decision Table node's children
(prompt configs + condition groups).

Single source of truth called from both the API serializer
(``ClassificationDecisionTableNodeSerializer``) and the single-node service
(``ClassificationDecisionTableNodeService``) so the two paths can't drift.

Keying rules:
- prompt configs   -> ``prompt_key`` (stable, unique per node)
- route-coded groups -> ``(node, route_code)`` (DB-enforced unique)
- route-code-less groups -> matched positionally by ``order``. They have no
  DB-unique key (the model only enforces uniqueness on ``(node, route_code)``),
  and the client sends a full ordered snapshot with no ids, so matching on
  ``group_name`` is unsafe: duplicate names are a normal user state and would
  otherwise raise ``MultipleObjectsReturned`` or silently collapse rows.
"""

from collections import Counter
from typing import Any

from rest_framework import serializers
from src.shared.models.decision_models import DECISION_PROMPT_KIND, LLM_PROMPT_KIND
from tables.exceptions import (
    PromptNotFoundError,
    SectionIdConflictError,
    SectionNotFoundError,
)
from tables.models.graph_models import (
    ClassificationConditionGroup,
    ClassificationConditionGroupSection,
    ClassificationDecisionTablePrompt,
)
from tables.serializers.utils.mixins import assert_node_ref_in_graph

# Columns a condition group takes directly from input; shared with graph bulk save, which
# builds groups from request dicts no serializer has validated. `prompt` and `section`
# are not here: both are resolved among the node's own rows. An allow-list rather than a
# denylist, so an FK attname (`classification_decision_table_node_id`, `prompt_id`,
# `section_id`) can never be mass-assigned from the request.
CLASSIFICATION_CONDITION_GROUP_INPUT_FIELDS = frozenset(
    {
        "group_name",
        "order",
        "expression",
        "manipulation",
        "continue_flag",
        "next_node_id",
        "dock_visible",
        "field_expressions",
        "field_manipulations",
        "route_code",
        "metadata",
    }
)

# Input columns written only when a group is created: `route_code` is the key an existing
# group is matched on, so an update never changes it.
CLASSIFICATION_CONDITION_GROUP_CREATE_ONLY_FIELDS = frozenset({"route_code"})

# Fields bulk_update writes back on an existing condition group. Derived from the input
# allow-list, so a new input column is updatable unless it is declared create-only above.
CLASSIFICATION_CONDITION_GROUP_UPDATE_FIELDS = sorted(
    (
        CLASSIFICATION_CONDITION_GROUP_INPUT_FIELDS
        - CLASSIFICATION_CONDITION_GROUP_CREATE_ONLY_FIELDS
    )
    | {"prompt", "section"}
)


def sync_classification_decision_table_children(
    node, *, prompt_configs_data=None, condition_groups_data=None, sections_data=None
):
    """Reconcile a CDT node's prompt configs, sections, and condition groups
    from validated data.

    Prompt configs and sections are synced first so condition groups can
    resolve their ``prompt``/``section`` FKs against the node's current rows.
    ``None`` means "not in this payload — leave untouched"; an empty list
    means "remove all".
    """
    if prompt_configs_data is not None:
        _sync_prompt_configs(node, prompt_configs_data)
    if sections_data is not None:
        sections_by_id = _sync_condition_group_sections(node, sections_data)
    else:
        sections_by_id = {str(s.id): s for s in node.sections.all()}
    if condition_groups_data is not None:
        _sync_condition_groups(node, condition_groups_data, sections_by_id)


def _sync_prompt_configs(node, prompt_configs_data):
    incoming_keys = [pd["prompt_key"] for pd in prompt_configs_data]
    key_counts = Counter(incoming_keys)
    duplicate_key = next((key for key in incoming_keys if key_counts[key] > 1), None)
    if duplicate_key is not None:
        raise serializers.ValidationError(
            {
                "prompt_configs": {
                    duplicate_key: {"prompt_key": "Each prompt name can appear only once."}
                }
            }
        )
    existing_by_key = {
        row.prompt_key: row
        for row in ClassificationDecisionTablePrompt.objects.filter(cdt_node=node)
    }
    for prompt_data in prompt_configs_data:
        _assert_prompt_kind_fields(prompt_data, existing_by_key.get(prompt_data["prompt_key"]))
    ClassificationDecisionTablePrompt.objects.filter(cdt_node=node).exclude(
        prompt_key__in=incoming_keys
    ).delete()
    for prompt_data in prompt_configs_data:
        defaults = {k: v for k, v in prompt_data.items() if k != "prompt_key"}
        ClassificationDecisionTablePrompt.objects.update_or_create(
            cdt_node=node,
            prompt_key=prompt_data["prompt_key"],
            defaults=defaults,
        )


def _assert_prompt_kind_fields(prompt_data, existing):
    """Refuse a prompt entry that changes its kind or carries the other kind's config.

    Saves merge into the stored row, so the kind in force is the sent one, else the
    stored one, else ``llm``. Raised here as 400s so the database constraint is never hit.
    """
    sent_kind = prompt_data.get("kind")
    errors = {}
    if existing is not None and sent_kind is not None and sent_kind != existing.kind:
        errors["kind"] = "Delete the entry and add a new one to change its kind."
    effective_kind = sent_kind or (existing.kind if existing else LLM_PROMPT_KIND)
    if effective_kind == LLM_PROMPT_KIND and prompt_data.get("decision_config") is not None:
        errors.setdefault("kind", "Set kind to decision to use a decision model config.")
    if effective_kind == DECISION_PROMPT_KIND and prompt_data.get("llm_config") is not None:
        errors["llm_config"] = "A decision model entry can't have an LLM config."
    if errors:
        raise serializers.ValidationError({"prompt_configs": {prompt_data["prompt_key"]: errors}})


def assert_distinct_section_ids(sections_data):
    """Refuse validated sections that lack an id or repeat one.

    Sections are upserted by id, so a repeat would silently overwrite the earlier one.
    Shared by the single-node service and graph bulk save, which call it before any write.
    """
    if any("id" not in section for section in sections_data):
        raise serializers.ValidationError({"sections": ["Each section must have an id."]})
    if len({section["id"] for section in sections_data}) != len(sections_data):
        raise serializers.ValidationError({"sections": ["Section ids must be unique."]})


def assert_unique_route_codes(condition_groups_data):
    """Refuse validated condition groups that repeat a route code.

    Groups are upserted by route code, so a repeat would overwrite the earlier group or
    violate the unique constraint. Groups without a code are never a repeat.
    Shared by the single-node service and graph bulk save, which call it before any write.
    """
    route_codes = [
        group["route_code"] for group in condition_groups_data if group.get("route_code")
    ]
    if len(set(route_codes)) != len(route_codes):
        raise serializers.ValidationError({"condition_groups": ["Route codes must be unique."]})


def _sync_condition_group_sections(node, sections_data):
    """Reconcile a CDT node's condition-group sections (name + metadata).

    Sections use a client-generated UUID as their real PK, so a section
    referenced by a condition group in the same payload can be resolved
    before it's ever been queried from the DB. ``id`` collisions across
    nodes are surfaced as ``SectionIdConflictError`` rather than a raw
    ``IntegrityError``. The lookup includes soft-deleted rows: their ids still
    occupy the primary key.
    """
    incoming_ids = {s["id"] for s in sections_data}
    node.sections.exclude(id__in=incoming_ids).delete()
    sections_by_id = {}
    for section_data in sections_data:
        existing = ClassificationConditionGroupSection.all_objects.filter(
            id=section_data["id"]
        ).first()
        if existing is not None and existing.classification_decision_table_node_id != node.id:
            raise SectionIdConflictError(section_data["id"])

        section, _ = ClassificationConditionGroupSection.objects.update_or_create(
            id=section_data["id"],
            defaults={
                "classification_decision_table_node": node,
                "name": section_data.get("name", ""),
                "metadata": section_data.get("metadata", {}),
            },
        )
        sections_by_id[str(section.id)] = section
    return sections_by_id


def _resolve_group_section(
    group_data: dict[str, Any],
    sections_by_id: dict[str, ClassificationConditionGroupSection],
) -> ClassificationConditionGroupSection | None:
    """Resolve a condition group's section among this node's sections.

    Returns ``None`` if no section is referenced; raises
    ``SectionNotFoundError`` if a reference is given but not found.
    """
    section_id = group_data.get("section")
    if not section_id:
        return None
    section = sections_by_id.get(str(section_id))
    if section is None:
        raise SectionNotFoundError(section_id)
    return section


def resolve_group_prompt(
    prompt_key: str | None,
    prompt_id: int | None,
    prompt_by_key: dict[str, ClassificationDecisionTablePrompt],
    prompt_by_id: dict[int, ClassificationDecisionTablePrompt],
) -> ClassificationDecisionTablePrompt | None:
    """Resolve a condition group's prompt among this node's prompts.

    Shared by the single-node sync and graph bulk save so both resolve alike.
    ``prompt_key`` wins over ``prompt_id``: it is the only reference that can
    link a prompt created in the same payload, and it survives the prompt
    being re-created under a new pk.

    A key that matches none of this node's prompts unlinks the group instead of
    failing: the flow editor keeps a group's key after its prompt is deleted or
    renamed (the grid shows it as deleted) and sends it on every save. That
    matches the FK's ``on_delete=SET_NULL``. Both lookups are node-local, so
    another node's prompt is never attached.

    Returns:
        The prompt, or ``None`` when no reference is given or the key is unknown,
        which clears the group's prompt.

    Raises:
        PromptNotFoundError: No key is given and ``prompt_id`` is not one of this
            node's prompts.
    """
    if prompt_key:
        return prompt_by_key.get(prompt_key)

    if prompt_id is not None:
        prompt = prompt_by_id.get(prompt_id)
        if prompt is None:
            raise PromptNotFoundError(prompt_id)
        return prompt

    return None


def _sync_condition_groups(node, condition_groups_data, sections_by_id):
    graph = node.graph
    node_prompts = list(ClassificationDecisionTablePrompt.objects.filter(cdt_node=node))
    prompt_by_id = {p.id: p for p in node_prompts}
    prompt_by_key = {p.prompt_key: p for p in node_prompts}

    # Normalize payload rows once: keep input columns only, resolve prompt/section FKs.
    rows = []
    for group_data in condition_groups_data:
        gd = {
            k: v for k, v in group_data.items() if k in CLASSIFICATION_CONDITION_GROUP_INPUT_FIELDS
        }
        assert_node_ref_in_graph(
            node_id=gd.get("next_node_id"),
            graph=graph,
            field="condition_groups.next_node_id",
        )
        gd["prompt"] = resolve_group_prompt(
            group_data.get("prompt_key"), group_data.get("prompt_id"), prompt_by_key, prompt_by_id
        )
        gd["section"] = _resolve_group_section(group_data, sections_by_id)
        rows.append(gd)

    routed = [gd for gd in rows if gd.get("route_code")]
    unrouted = [gd for gd in rows if not gd.get("route_code")]

    to_update = []
    to_create = []

    # --- route-coded groups: upsert on the unique (node, route_code) ---
    incoming_route_codes = {gd["route_code"] for gd in routed}
    node.condition_groups.exclude(route_code__isnull=True).exclude(
        route_code__in=incoming_route_codes
    ).delete()
    existing_by_rc = {
        g.route_code: g for g in node.condition_groups.exclude(route_code__isnull=True)
    }
    for gd in routed:
        existing = existing_by_rc.get(gd["route_code"])
        if existing is not None:
            for attr, val in gd.items():
                setattr(existing, attr, val)
            to_update.append(existing)
        else:
            to_create.append(
                ClassificationConditionGroup(classification_decision_table_node=node, **gd)
            )

    # --- route-code-less groups: no unique key, match positionally by order ---
    existing_unrouted = list(
        node.condition_groups.filter(route_code__isnull=True).order_by("order", "id")
    )
    unrouted.sort(key=lambda gd: gd.get("order") or 0)
    for index, gd in enumerate(unrouted):
        if index < len(existing_unrouted):
            existing = existing_unrouted[index]
            for attr, val in gd.items():
                setattr(existing, attr, val)
            to_update.append(existing)
        else:
            to_create.append(
                ClassificationConditionGroup(classification_decision_table_node=node, **gd)
            )
    surplus_ids = [g.id for g in existing_unrouted[len(unrouted) :]]

    if surplus_ids:
        ClassificationConditionGroup.objects.filter(id__in=surplus_ids).delete()
    if to_update:
        ClassificationConditionGroup.objects.bulk_update(
            to_update, CLASSIFICATION_CONDITION_GROUP_UPDATE_FIELDS
        )
    if to_create:
        ClassificationConditionGroup.objects.bulk_create(to_create)
