from tables.services.graph_bulk_save_service.factories.base import NodeSaveableFactory
from tables.services.graph_bulk_save_service.factories.routing_refs import (
    parse_optional_routing_ref,
)
from tables.services.graph_bulk_save_service.saveables import (
    HumanApprovalNodeSaveable,
    _HumanApprovalNodeRoutesSaveable,
)


class HumanApprovalNodeSaveableFactory(NodeSaveableFactory):
    """
    Factory for HumanApprovalNode.

    preprocess_data() pops the wire-only `*_next_node_temp_id` fields, checks each
    route pair like a decision table's, and keeps the parsed refs. A route given by
    temp_id is written as null first and filled in by the deferred saveable, once every
    node of the request has its id. Refs to routes the node's form does not have are
    dropped, as the serializer clears those fields.
    """

    _ROUTE_PAIRS = (
        ("approved_next_node_id", "approved_next_node_temp_id"),
        ("rejected_next_node_id", "rejected_next_node_temp_id"),
        ("answered_next_node_id", "answered_next_node_temp_id"),
        ("timeout_next_node_id", "timeout_next_node_temp_id"),
    )

    def preprocess_data(self, data: dict, payload_temp_ids: set) -> tuple[dict, dict]:
        preprocess_errors: list[str] = []
        route_refs = {}
        for id_field, temp_field in self._ROUTE_PAIRS:
            parsed = parse_optional_routing_ref(data, id_field, temp_field, payload_temp_ids)
            if parsed.error:
                preprocess_errors.append(parsed.error)
                continue
            if parsed.ref is None:
                data.setdefault(id_field, None)
                continue
            route_refs[id_field] = parsed.ref
            if parsed.ref.is_temp:
                data[id_field] = None
        return data, {"route_refs": route_refs, "preprocess_errors": preprocess_errors}

    def build(self, serializer, extra: dict, instance=None):
        return HumanApprovalNodeSaveable(serializer)

    def build_deferred(self, inner_saveable, extra: dict):
        route_refs = {
            field_name: ref
            for field_name, ref in extra.get("route_refs", {}).items()
            if field_name in inner_saveable.form_route_fields
        }
        if not route_refs:
            return None
        deferred = _HumanApprovalNodeRoutesSaveable(route_refs)
        inner_saveable._deferred = deferred
        return deferred
