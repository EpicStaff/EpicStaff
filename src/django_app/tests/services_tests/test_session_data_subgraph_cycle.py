"""A run whose subflows reference each other in a cycle is refused with a validation error,
not a RecursionError; acyclic subflow trees build their session data."""

import pytest
from django.utils import timezone

from tables.exceptions import SubGraphValidationError
from tables.models import Edge, Graph, PythonCode, PythonNode, StartNode, SubGraphNode
from tables.models.session_models import Session, SessionPrincipal
from tables.services.converter_service import ConverterService
from tables.services.redis_service import RedisService
from tables.services.session_manager_service import SessionManagerService


@pytest.fixture
def service():
    return SessionManagerService(redis_service=RedisService(), converter_service=ConverterService())


def _add_leaf_node(graph, start_node):
    """Give a graph with no subgraph reference a valid entry point via a PythonNode."""
    python_node = PythonNode.objects.create(
        graph=graph,
        node_name="leaf",
        python_code=PythonCode.objects.create(code="def main(): return 1"),
    )
    Edge.objects.create(graph=graph, start_node_id=start_node.pk, end_node_id=python_node.pk)


def _build_session_data(service, graph, start_node):
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.PENDING, variables={})
    SessionPrincipal.objects.create(session=session, kind=SessionPrincipal.ActionKind.TRIGGER)
    return service.create_session_data(session=session, start_node=start_node)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "references",
    [
        pytest.param([("A", "A")], id="self-loop"),
        pytest.param([("A", "B"), ("B", "A")], id="through-root"),
        pytest.param([("A", "B"), ("B", "C"), ("C", "D"), ("D", "B")], id="not-containing-root"),
    ],
)
def test_subflow_cycle_is_refused(default_org, service, references):
    names = sorted({name for reference in references for name in reference})
    graphs = {name: Graph.objects.create(name=f"Flow {name}", org=default_org) for name in names}
    starts = {name: StartNode.objects.create(graph=graph, variables={}) for name, graph in graphs.items()}
    for number, (owner, target) in enumerate(references, start=1):
        SubGraphNode.objects.create(
            graph=graphs[owner], subgraph=graphs[target], node_number=number, node_name=f"ref_{target}"
        )

    with pytest.raises(SubGraphValidationError):
        _build_session_data(service, graphs["A"], starts["A"])


@pytest.mark.django_db
def test_acyclic_diamond_builds_with_the_shared_subflow_once(default_org, service):
    """A → B, A → C, B → D, C → D."""
    graph_a, graph_b, graph_c, graph_d = (
        Graph.objects.create(name=f"Flow {name}", org=default_org) for name in "ABCD"
    )
    start_a, start_b, start_c, start_d = (
        StartNode.objects.create(graph=graph, variables={})
        for graph in (graph_a, graph_b, graph_c, graph_d)
    )
    node_ref_b = SubGraphNode.objects.create(graph=graph_a, subgraph=graph_b, node_number=1, node_name="ref_b")
    SubGraphNode.objects.create(graph=graph_a, subgraph=graph_c, node_number=2, node_name="ref_c")
    node_ref_d = SubGraphNode.objects.create(graph=graph_b, subgraph=graph_d, node_number=1, node_name="ref_d")
    node_ref_d2 = SubGraphNode.objects.create(graph=graph_c, subgraph=graph_d, node_number=1, node_name="ref_d2")
    Edge.objects.create(graph=graph_a, start_node_id=start_a.pk, end_node_id=node_ref_b.pk)
    Edge.objects.create(graph=graph_b, start_node_id=start_b.pk, end_node_id=node_ref_d.pk)
    Edge.objects.create(graph=graph_c, start_node_id=start_c.pk, end_node_id=node_ref_d2.pk)
    _add_leaf_node(graph_d, start_d)

    session_data = _build_session_data(service, graph_a, start_a)

    assert sorted(subgraph.id for subgraph in session_data.unique_subgraph_list) == sorted(
        [graph_b.id, graph_c.id, graph_d.id]
    )


@pytest.mark.django_db
def test_soft_deleted_subflow_node_does_not_close_a_cycle(default_org, service):
    graph_a = Graph.objects.create(name="Flow A", org=default_org)
    graph_b = Graph.objects.create(name="Flow B", org=default_org)
    start_a = StartNode.objects.create(graph=graph_a, variables={})
    start_b = StartNode.objects.create(graph=graph_b, variables={})
    node_ref_b = SubGraphNode.objects.create(graph=graph_a, subgraph=graph_b, node_number=1, node_name="ref_b")
    back_ref = SubGraphNode.objects.create(graph=graph_b, subgraph=graph_a, node_number=1, node_name="back_to_a")
    # active and soft_deleted_at must flip together, or the soft-delete CheckConstraint rejects the row.
    back_ref.active = False
    back_ref.soft_deleted_at = timezone.now()
    back_ref.save(update_fields=["active", "soft_deleted_at"])
    Edge.objects.create(graph=graph_a, start_node_id=start_a.pk, end_node_id=node_ref_b.pk)
    _add_leaf_node(graph_b, start_b)

    session_data = _build_session_data(service, graph_a, start_a)

    assert [subgraph.id for subgraph in session_data.unique_subgraph_list] == [graph_b.id]
