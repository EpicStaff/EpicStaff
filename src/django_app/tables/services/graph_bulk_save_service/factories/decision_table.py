from tables.services.graph_bulk_save_service.data_types import NodeRef
from tables.services.graph_bulk_save_service.factories.base import NodeSaveableFactory
from tables.services.graph_bulk_save_service.factories.routing_refs import (
    parse_optional_routing_ref,
)
from tables.services.graph_bulk_save_service.saveables import (
    DecisionTableNodeSaveable,
    _DecisionTableNodeRefsSaveable,
)


class DecisionTableNodeSaveableFactory(NodeSaveableFactory):
    """
    Factory for DecisionTableNode.

    preprocess_data() pops condition_groups and the three routing *_node_temp_id
    companion fields before the serializer runs, validates mutual exclusion and
    temp_id existence, and stores the parsed refs in extra.

    build_deferred() returns a _DecisionTableNodeRefsSaveable when any routing
    field carries a deferred (temp) reference, wiring it into the inner saveable
    so it is called back after the node and its condition groups are saved.

    Adding a new node type with routing temp_id refs:
    1. Create XxxNodeSaveableFactory(NodeSaveableFactory) following this pattern.
    2. Add one NodeTypeConfig line to NODE_TYPE_REGISTRY.
    """

    # Routing field pairs at the DecisionTableNode level.
    _NODE_ROUTING_PAIRS = (
        ("default_next_node_id", "default_next_node_temp_id"),
        ("next_error_node_id", "next_error_node_temp_id"),
    )
    # Routing field pair at the ConditionGroup level.
    _GROUP_ROUTING_PAIR = ("next_node_id", "next_node_temp_id")

    def preprocess_data(self, data: dict, payload_temp_ids: set) -> tuple[dict, dict]:
        # condition_groups (existing logic)
        condition_groups_data = data.pop("condition_groups", None)

        preprocess_errors: list[str] = []

        # node-level routing refs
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
                    # Neither provided — ensure field is explicitly null.
                    data.setdefault(id_field, None)

        # per-condition-group routing refs
        group_routing_refs: list[NodeRef | None] = []

        if condition_groups_data:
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
            "node_routing_refs": node_routing_refs,
            "group_routing_refs": group_routing_refs,
            "preprocess_errors": preprocess_errors,
        }
        return data, extra

    def build(self, serializer, extra: dict, instance=None):
        return DecisionTableNodeSaveable(
            serializer,
            extra.get("condition_groups"),
            instance=instance,
            # deferred_refs_saveable injected by build_deferred, not here
        )

    def build_deferred(self, inner_saveable, extra: dict):
        """
        Build a _DecisionTableNodeRefsSaveable if any routing field carries a ref,
        and wire it into the inner saveable so save() calls set_node_id /
        set_group_ids on it.  Returns the deferred saveable or None.
        """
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

        deferred = _DecisionTableNodeRefsSaveable(
            default_next_ref=default_next_ref,
            next_error_ref=next_error_ref,
            group_refs=group_routing_refs,
        )
        inner_saveable._deferred = deferred
        return deferred
