"""Flows in an import file are created subflows first, and a file whose flows use
each other in a cycle is refused.

The order is read off `_resolve_graph_order` directly: through `import_data` it only
shows as which flow got created first, which needs full flows for every case.
"""

import time

import pytest

from tables.import_export.enums import NodeType
from tables.import_export.registry import entity_registry
from tables.import_export.services.import_service import ImportService


def _flow(flow_id, *subflow_ids):
    return {
        "id": flow_id,
        "nodes": [
            {"node_type": NodeType.SUBGRAPH_NODE, "subgraph": subflow_id}
            for subflow_id in subflow_ids
        ],
    }


def _order(graphs):
    return [graph["id"] for graph in ImportService(entity_registry)._resolve_graph_order(graphs)]


@pytest.mark.parametrize(
    ("graphs", "expected_order"),
    [
        ([_flow(1), _flow(2)], [1, 2]),
        ([_flow(2, 1), _flow(1)], [1, 2]),
        # Flows with no dependency keep file order, then the flows they unblock in file order.
        ([_flow(3, 1), _flow(2, 1), _flow(1), _flow(4)], [1, 4, 3, 2]),
        ([_flow(1, 2, 3), _flow(2, 4), _flow(3, 4), _flow(4)], [4, 2, 3, 1]),
        # A subflow that is not in the file does not hold the flow back.
        ([_flow(1, 999)], [1]),
        ([_flow(2, 1, 1), _flow(1)], [1, 2]),
    ],
    ids=[
        "independent",
        "subflow-first",
        "breadth-first-file-order",
        "diamond",
        "subflow-outside-file",
        "same-subflow-twice",
    ],
)
def test_subflows_are_created_before_the_flows_that_use_them(graphs, expected_order):
    assert _order(graphs) == expected_order


@pytest.mark.parametrize(
    "graphs",
    [
        [_flow(1), _flow(2, 1, 3), _flow(3, 2)],
        [_flow(1), _flow(2, 2)],
    ],
    ids=["cycle-behind-acyclic-prefix", "flow-using-itself"],
)
def test_a_file_whose_flows_use_each_other_is_refused(graphs):
    with pytest.raises(ValueError):
        _order(graphs)


def test_many_flows_using_one_subflow_sort_in_linear_time():
    """Ordering runs inside the import transaction, so it must not grow with the square
    of the flow count: 100,000 flows that all use flow 0 sort in well under a second
    when linear and take over a minute when quadratic."""
    flow_count = 100_000
    graphs = [_flow(0)] + [_flow(flow_id, 0) for flow_id in range(1, flow_count)]

    start = time.perf_counter()
    order = _order(graphs)
    elapsed = time.perf_counter() - start

    assert order == list(range(flow_count))
    assert elapsed < 5
