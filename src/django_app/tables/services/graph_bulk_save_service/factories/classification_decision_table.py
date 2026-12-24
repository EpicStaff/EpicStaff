from uuid import UUID

from rest_framework.exceptions import ValidationError
from tables.serializers.model_serializers.node_serializers.flow_control_serializers import (
    ClassificationConditionGroupSectionSerializer,
    ClassificationConditionGroupSerializer,
)
from tables.services.classification_decision_table_node_children import (
    CLASSIFICATION_CONDITION_GROUP_INPUT_FIELDS,
    assert_distinct_section_ids,
    assert_unique_route_codes,
)
from tables.services.graph_bulk_save_service.data_types import NodeRef
from tables.services.graph_bulk_save_service.factories.base import NodeSaveableFactory
from tables.services.graph_bulk_save_service.factories.routing_refs import (
    parse_optional_routing_ref,
)
from tables.services.graph_bulk_save_service.saveables import (
    ClassificationDecisionTableNodeSaveable,
    _ClassificationDecisionTableNodeRefsSaveable,
)


class ClassificationDecisionTableNodeSaveableFactory(NodeSaveableFactory):
    _NODE_ROUTING_PAIRS = (
        ("default_next_node_id", "default_next_node_temp_id"),
        ("next_error_node_id", "next_error_node_temp_id"),
    )
    _GROUP_ROUTING_PAIR = ("next_node_id", "next_node_temp_id")

    def preprocess_data(self, data: dict, payload_temp_ids: set) -> tuple[dict, dict]:
        condition_groups_data = data.pop("condition_groups", None)
        sections_data = data.pop("sections", None)

        preprocess_errors: list = []
        node_routing_refs: dict[str, NodeRef | None] = {}

        for id_field, temp_field in self._NODE_ROUTING_PAIRS:
            parsed = parse_optional_routing_ref(data, id_field, temp_field, payload_temp_ids)
            if parsed.error:
                preprocess_errors.append(parsed.error)
            else:
                node_routing_refs[id_field] = parsed.ref
                if parsed.ref is not None and parsed.ref.is_temp:
                    data[id_field] = None
                elif parsed.ref is None:
                    data.setdefault(id_field, None)

        # The saveable reads each section's id, so a malformed section must stop here.
        # The validated ids are UUID objects, so a group's `section` reference is
        # normalised to the same canonical form below. None keeps the stored sections.
        if sections_data is not None:
            sections_serializer = ClassificationConditionGroupSectionSerializer(
                data=sections_data, many=True
            )
            if sections_serializer.is_valid():
                sections_data = sections_serializer.validated_data
                try:
                    assert_distinct_section_ids(sections_data)
                except ValidationError as error:
                    preprocess_errors.append(error.detail)
            else:
                preprocess_errors.append({"sections": sections_serializer.errors})

        # Validate the groups with the single-node field definitions, then write the
        # validated (coerced, trimmed) column values back into each group dict: the
        # saveable builds rows from these dicts, and a value DRF accepts but the model
        # field rejects ("yes" for a boolean, "3.0" for an integer) must not reach the DB.
        # Only keys the client sent are replaced, since a missing key keeps the stored
        # value on update. Unknown keys (next_node_temp_id) are ignored here and handled
        # below; prompt, prompt_key and section stay raw, they resolve node-locally.
        groups_valid = True
        if condition_groups_data is not None:
            groups_serializer = ClassificationConditionGroupSerializer(
                data=condition_groups_data, many=True
            )
            groups_valid = groups_serializer.is_valid()
            if groups_valid:
                for group_data, validated_group in zip(
                    condition_groups_data, groups_serializer.validated_data, strict=True
                ):
                    for column in CLASSIFICATION_CONDITION_GROUP_INPUT_FIELDS & group_data.keys():
                        group_data[column] = validated_group[column]
                    if "section" in group_data:
                        group_data["section"] = self._canonical_section_reference(
                            group_data["section"]
                        )
                try:
                    assert_unique_route_codes(condition_groups_data)
                except ValidationError as error:
                    preprocess_errors.append(error.detail)
            else:
                preprocess_errors.append({"condition_groups": groups_serializer.errors})

        group_routing_refs: list[NodeRef | None] = []

        if condition_groups_data and groups_valid:
            id_field, temp_field = self._GROUP_ROUTING_PAIR
            for group_idx, group_data in enumerate(condition_groups_data):
                parsed = parse_optional_routing_ref(
                    group_data,
                    id_field,
                    temp_field,
                    payload_temp_ids,
                    context=f"condition_groups[{group_idx}]",
                )
                if parsed.error:
                    preprocess_errors.append(parsed.error)
                    group_routing_refs.append(None)
                else:
                    group_routing_refs.append(parsed.ref)
                    if parsed.ref is not None and parsed.ref.is_temp:
                        group_data[id_field] = None
                    elif parsed.ref is None:
                        group_data.setdefault(id_field, None)

        extra = {
            "condition_groups": condition_groups_data,
            "sections": sections_data,
            "node_routing_refs": node_routing_refs,
            "group_routing_refs": group_routing_refs,
            "preprocess_errors": preprocess_errors,
        }
        return data, extra

    def build(self, serializer, extra: dict, instance=None):
        return ClassificationDecisionTableNodeSaveable(
            serializer,
            extra.get("condition_groups"),
            extra.get("sections"),
            instance=instance,
        )

    def build_deferred(self, inner_saveable, extra: dict):
        node_routing_refs: dict = extra.get("node_routing_refs", {})
        group_routing_refs: list = extra.get("group_routing_refs", [])

        default_next_ref = node_routing_refs.get("default_next_node_id")
        next_error_ref = node_routing_refs.get("next_error_node_id")

        has_any_ref = (
            default_next_ref is not None
            or next_error_ref is not None
            or any(r is not None for r in group_routing_refs)
        )
        if not has_any_ref:
            return None

        deferred = _ClassificationDecisionTableNodeRefsSaveable(
            default_next_ref=default_next_ref,
            next_error_ref=next_error_ref,
            group_refs=group_routing_refs,
        )
        inner_saveable._deferred = deferred
        return deferred

    @staticmethod
    def _canonical_section_reference(section):
        """Return a section reference as the canonical uuid string; keep one that is not a uuid.

        An unparseable reference stays as sent so SectionNotFoundError reports it.
        """
        try:
            return str(UUID(str(section)))
        except ValueError:
            return section
