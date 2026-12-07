import pytest

from ai_models.services.org_default_model_resolver import OrgDefaultModelResolver
from tables.models import Edge, KeyValueNode, KeyValueTable, StartNode
from tables.services.session_manager_service import SessionManagerService


@pytest.mark.django_db
def test_graph_data_carries_key_value_nodes(graph, default_org):
    table = KeyValueTable.objects.create(org=default_org, name="Customers")
    node = KeyValueNode.objects.create(
        graph=graph,
        node_name="persist",
        node_number=2,
        key_value_table=table,
        mode="write",
        entries=[{"key": "profile_{variables.user.id}", "value": "variables.profile"}],
        input_map={},
    )
    # _build_graph_data requires a resolvable entrypoint before it will return.
    start_node = StartNode.objects.create(graph=graph, variables={})
    Edge.objects.create(graph=graph, start_node_id=start_node.id, end_node_id=node.id)

    # _build_graph_data has no public wrapper; it is the unit that assembles GraphData.
    graph_data = SessionManagerService()._build_graph_data(
        graph,
        None,
        None,
        start_node=start_node,
        default_model_resolver=OrgDefaultModelResolver(graph.org_id, roles=()),
    )

    [carried] = graph_data.key_value_node_list
    assert carried.node_name == f"persist #2 #{node.id}"
    assert carried.key_value_table_id == table.id
    assert carried.mode == "write"
    assert carried.entries == [
        {"key": "profile_{variables.user.id}", "value": "variables.profile"}
    ]
