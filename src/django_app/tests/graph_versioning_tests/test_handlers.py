"""Restoring a snapshot whose subflow or webhook trigger is gone keeps the node and
nulls only that reference, with a warning naming the node and the field."""

import pytest

from tables.import_export.enums import EntityType


@pytest.mark.parametrize(
    ("node_fixture", "field", "entity_type"),
    [
        ("subgraph_node_dict", "subgraph", EntityType.GRAPH),
        ("webhook_trigger_node_dict", "webhook_trigger", EntityType.WEBHOOK_TRIGGER),
        ("telegram_trigger_node_dict", "webhook_trigger", EntityType.WEBHOOK_TRIGGER),
    ],
    ids=["subflow", "webhook-trigger", "telegram-trigger"],
)
def test_missing_reference_is_nulled_and_the_node_kept(
    manager, request, node_fixture, field, entity_type
):
    node = request.getfixturevalue(node_fixture)
    missing_id = node[field]

    filtered, warnings = manager.filter_snapshot(
        {"nodes": [node], "edge_list": []}, {entity_type.value: [missing_id]}, {}
    )

    [kept] = filtered["nodes"]
    assert kept["id"] == node["id"]
    assert kept[field] is None
    assert [
        (warning["type"], warning["node_id"], warning["field"], warning["missing_id"])
        for warning in warnings
    ] == [("fk_nulled", node["id"], field, missing_id)]
