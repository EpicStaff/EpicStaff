"""The "#N" badge numbers the server issues to nodes of a flow.

Contract (src/django_app, tables/services/node_number_service.py `NodeNumberService`,
tables/services/graph_bulk_save_service/service.py `_assign_node_numbers`,
tables/models/graph_models.py `Graph.node_number_seq`):
- every flow has a counter, `node_number_seq` (read only, in the flow body), starting at 0; a
  numbered node (Python, Task, Agent, Knowledge, ... not Start or End) gets the next number from it
  when it is created, so the first node is #1;
- nodes created by one save take one contiguous block above the counter, in the order of their
  optional `node_number_hint` (the badge the editor showed; unhinted nodes last, ties in payload
  order). A hint never sets a number, and neither does a `node_number` in the body: the number is
  always the counter's;
- the counter only goes up: deleting a node frees nothing, so a later node never reuses a number a
  deleted (or still existing) node held, and surviving nodes keep theirs;
- the counter belongs to one flow: another flow numbers from 1 again.

Not covered here: a copy renumbers 1..K (test_flow_copy.py), a version restore keeps numbers and
does not lower the counter (test_flow_versions.py), an import rewinds the counter (the import
tests).
"""

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flow_edits import get_graph, node_numbers, python_node_item, python_nodes_by_name, save_flow
from helpers.flows import CreatedFlow, create_python_flow
from helpers.payloads import PYTHON_NODE_NAME


@pytest.fixture
def flow(user_client: ApiClient) -> CreatedFlow:
    return create_python_flow(user_client, f"e2e-node-numbers-{unique_suffix()}")


def add_nodes(client: ApiClient, graph: dict, *items: dict) -> dict:
    """Save `items` as new Python nodes from the flow's current version; return the saved flow."""
    return save_flow(client, graph["id"], graph["save_version"], python_nodes=list(items)).json()


def test_the_first_numbered_node_is_number_one(flow: CreatedFlow) -> None:
    [python_node] = flow.saved["python_node_list"]
    assert python_node["node_number"] == 1
    assert flow.saved["node_number_seq"] == 1


def test_nodes_created_together_take_one_block_in_hint_order(user_client: ApiClient, flow: CreatedFlow) -> None:
    graph_id = flow.graph_id
    saved = add_nodes(
        user_client,
        flow.saved,
        python_node_item(graph_id, "hint_30", node_number_hint=30),
        python_node_item(graph_id, "hint_10", node_number_hint=10),
        python_node_item(graph_id, "hint_20", node_number_hint=20),
        python_node_item(graph_id, "no_hint"),
    )
    assert node_numbers(saved) == {
        PYTHON_NODE_NAME: 1,
        "hint_10": 2,
        "hint_20": 3,
        "hint_30": 4,
        "no_hint": 5,
    }
    assert saved["node_number_seq"] == 5


def test_a_number_in_the_body_is_ignored(user_client: ApiClient, flow: CreatedFlow) -> None:
    saved = add_nodes(user_client, flow.saved, python_node_item(flow.graph_id, "claims_99", node_number=99))
    assert python_nodes_by_name(saved)["claims_99"]["node_number"] == 2
    assert saved["node_number_seq"] == 2


def test_numbers_keep_increasing_across_saves(user_client: ApiClient, flow: CreatedFlow) -> None:
    graph_id = flow.graph_id
    first = add_nodes(user_client, flow.saved, python_node_item(graph_id, "second_node"))
    second = add_nodes(user_client, first, python_node_item(graph_id, "third_node"))
    assert node_numbers(second) == {PYTHON_NODE_NAME: 1, "second_node": 2, "third_node": 3}


def test_a_deleted_nodes_number_is_not_reused(user_client: ApiClient, flow: CreatedFlow) -> None:
    graph_id = flow.graph_id
    saved = add_nodes(
        user_client,
        flow.saved,
        python_node_item(graph_id, "middle"),
        python_node_item(graph_id, "last"),
    )
    assert node_numbers(saved) == {PYTHON_NODE_NAME: 1, "middle": 2, "last": 3}
    nodes = python_nodes_by_name(saved)

    # Delete the highest number and a middle one in one save: the counter does not fall back.
    after_delete = save_flow(
        user_client,
        graph_id,
        saved["save_version"],
        deleted_python_node_ids=[nodes["last"]["id"], nodes["middle"]["id"]],
    ).json()
    assert node_numbers(after_delete) == {PYTHON_NODE_NAME: 1}
    assert after_delete["node_number_seq"] == 3

    replacement = add_nodes(user_client, after_delete, python_node_item(graph_id, "replacement"))
    assert node_numbers(replacement) == {PYTHON_NODE_NAME: 1, "replacement": 4}
    assert get_graph(user_client, graph_id)["node_number_seq"] == 4


def test_the_counter_belongs_to_one_flow(user_client: ApiClient, flow: CreatedFlow) -> None:
    add_nodes(user_client, flow.saved, python_node_item(flow.graph_id, "busy_flow_node"))
    other = create_python_flow(user_client, f"e2e-node-numbers-other-{unique_suffix()}")
    assert node_numbers(other.saved) == {PYTHON_NODE_NAME: 1}
    assert other.saved["node_number_seq"] == 1
