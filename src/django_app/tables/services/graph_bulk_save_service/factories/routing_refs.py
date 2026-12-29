from tables.services.graph_bulk_save_service.data_types import NodeRef, ParsedNodeRef


def parse_optional_routing_ref(
    data: dict,
    id_field: str,
    temp_field: str,
    payload_temp_ids: set,
    context: str = "",
) -> ParsedNodeRef:
    """
    Parse one optional routing ref pair from data (mutates: pops temp_field).

    Rules (nullable field — "at most one"):
      - Both provided → error
      - Only temp_id  → NodeRef(is_temp=True, ...), must exist in payload_temp_ids
      - Only real id  → NodeRef(is_temp=False, ...)
      - Neither       → ref is None (field stays null)
    """
    node_id = data.get(id_field)
    temp_id = data.pop(temp_field, None)  # always strip wire-only field

    has_id = node_id is not None
    has_temp = temp_id is not None

    prefix = f"{context}: " if context else ""

    if has_id and has_temp:
        return ParsedNodeRef(
            error=f"{prefix}Provide at most one of {id_field} or {temp_field}, not both."
        )

    if has_temp:
        temp_str = str(temp_id)
        if temp_str not in payload_temp_ids:
            return ParsedNodeRef(
                error=(
                    f"{prefix}{temp_field}={temp_str!r} does not match any temp_id "
                    f"in the node lists of this request."
                )
            )
        return ParsedNodeRef(ref=NodeRef(is_temp=True, value=temp_str))

    if has_id:
        return ParsedNodeRef(ref=NodeRef(is_temp=False, value=node_id))

    # Neither provided — field should be null.
    return ParsedNodeRef()
