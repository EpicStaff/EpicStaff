"""Data model and wire contract of a subflow node that runs its child flow as a separate session."""

import pytest

from tables.exceptions import SubGraphValidationError
from tables.models import Edge, Graph, StartNode, SubGraphNode
from tables.models.session_models import Session
from tables.services.converter_service import ConverterService
from tables.services.copy_services.graph_copy_service import GraphCopyService
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec


@pytest.fixture
def parent_and_child_graphs(default_org):
    parent = Graph.objects.create(name="parent", org=default_org)
    child = Graph.objects.create(name="child", org=default_org)
    return parent, child


@pytest.mark.django_db
@pytest.mark.parametrize("separate_session", [True, False])
def test_converter_sends_id_and_separate_session(parent_and_child_graphs, separate_session):
    parent, child = parent_and_child_graphs
    node = SubGraphNode.objects.create(
        graph=parent, subgraph=child, node_name="sub", separate_session=separate_session
    )

    data = ConverterService().convert_subgraph_node_to_pydantic(node, child)

    assert data.id == node.id
    assert data.separate_session is separate_session
    assert data.subgraph_id == child.id


@pytest.mark.django_db
@pytest.mark.parametrize("separate_session", [True, False])
def test_copying_a_flow_keeps_separate_session(parent_and_child_graphs, default_org, separate_session):
    parent, child = parent_and_child_graphs
    SubGraphNode.objects.create(
        graph=parent, subgraph=child, node_name="sub", separate_session=separate_session
    )

    copied_graph = GraphCopyService().copy(parent, org_id=default_org.id).instance

    assert copied_graph.subgraph_node_list.get().separate_session is separate_session


@pytest.mark.django_db
def test_dispatch_cycle_is_refused_at_run_start(default_org):
    graph = Graph.objects.create(name="loop", org=default_org)
    start = StartNode.objects.create(graph=graph, variables={})
    node = SubGraphNode.objects.create(
        graph=graph, subgraph=graph, node_number=1, node_name="self", separate_session=True
    )
    Edge.objects.create(graph=graph, start_node_id=start.pk, end_node_id=node.pk)

    with pytest.raises(SubGraphValidationError):
        SessionManagerService().run_session(
            graph_id=graph.id, variables={}, trigger=TriggerSpec.manual()
        )


@pytest.mark.django_db
def test_dispatch_back_to_the_flow_from_an_inline_subflow_is_refused_at_run_start(default_org):
    flow_a = Graph.objects.create(name="A", org=default_org)
    flow_b = Graph.objects.create(name="B", org=default_org)
    start_a = StartNode.objects.create(graph=flow_a, variables={})
    inline_b = SubGraphNode.objects.create(
        graph=flow_a, subgraph=flow_b, node_number=1, node_name="run B", separate_session=False
    )
    Edge.objects.create(graph=flow_a, start_node_id=start_a.pk, end_node_id=inline_b.pk)
    start_b = StartNode.objects.create(graph=flow_b, variables={})
    dispatch_a = SubGraphNode.objects.create(
        graph=flow_b, subgraph=flow_a, node_number=1, node_name="start A", separate_session=True
    )
    Edge.objects.create(graph=flow_b, start_node_id=start_b.pk, end_node_id=dispatch_a.pk)

    with pytest.raises(SubGraphValidationError, match="creates a cycle"):
        SessionManagerService().run_session(
            graph_id=flow_a.id, variables={}, trigger=TriggerSpec.manual()
        )

    # Refused before crew gets it: no session of A is left running.
    assert not Session.objects.filter(graph=flow_a, status__in=Session.ACTIVE_STATUSES).exists()
