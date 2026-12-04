"""Optimistic lock of a flow save: a stale `save_version` is refused and writes nothing.

Contract (src/django_app, tables/models/graph_models.py `Graph.increment_version_if_current`,
tables/services/graph_bulk_save_service/service.py `GraphBulkSaveService.save`):
- a flow carries `save_version` (1 when created); every successful bulk save
  (`POST /api/graphs/<id>/save/`) and every update of the flow itself (`PATCH /api/graphs/<id>/`)
  must send the version it loaded and moves it up by one;
- a save from any other version is answered 409 `graph_version_conflict` (the message names the
  `current_version`), and nothing of it is stored: no node is created, none deleted, and the
  node-number counter does not move (the version is checked before any write);
- two saves from the same base version that run at the same time: exactly one wins, the other
  gets the 409, because the version bump is one atomic conditional UPDATE;
- after a conflict the client reloads the flow and saves again from the new version.
"""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from helpers.api import ApiClient, assert_error
from helpers.bootstrap import unique_suffix
from helpers.flow_edits import get_graph, python_node_item, python_nodes_by_name, save_flow
from helpers.flows import CreatedFlow, create_python_flow
from helpers.payloads import PYTHON_NODE_NAME

CONFLICT_CODE = "graph_version_conflict"


@pytest.fixture
def flow(user_client: ApiClient) -> CreatedFlow:
    return create_python_flow(user_client, f"e2e-save-lock-{unique_suffix()}")


def test_a_save_moves_the_version_up_by_one(user_client: ApiClient, flow: CreatedFlow) -> None:
    assert flow.created["save_version"] == 1
    assert flow.saved["save_version"] == 2
    saved = save_flow(
        user_client, flow.graph_id, 2, python_nodes=[python_node_item(flow.graph_id, "adds_one")]
    ).json()
    assert saved["save_version"] == 3
    assert get_graph(user_client, flow.graph_id)["save_version"] == 3


def test_second_save_from_the_same_base_version_is_refused_and_stores_nothing(
    user_client: ApiClient, flow: CreatedFlow
) -> None:
    graph_id = flow.graph_id
    base_version = flow.saved["save_version"]
    first = save_flow(
        user_client, graph_id, base_version, python_nodes=[python_node_item(graph_id, "first_writer")]
    ).json()
    assert first["save_version"] == base_version + 1

    # The stale save adds a node and deletes the original one: none of it may happen.
    original_node = python_nodes_by_name(first)[PYTHON_NODE_NAME]
    stale = save_flow(
        user_client,
        graph_id,
        base_version,
        python_nodes=[python_node_item(graph_id, "second_writer")],
        deleted_python_node_ids=[original_node["id"]],
        expect=None,
    )
    envelope = assert_error(stale, 409, CONFLICT_CODE)
    assert f"current_version: {first['save_version']}" in envelope["message"]

    unchanged = get_graph(user_client, graph_id)
    assert set(python_nodes_by_name(unchanged)) == {PYTHON_NODE_NAME, "first_writer"}
    assert unchanged["save_version"] == first["save_version"]
    assert unchanged["node_number_seq"] == first["node_number_seq"]
    assert len(unchanged["edge_list"]) == len(first["edge_list"])


def test_reloading_and_saving_again_works_after_a_conflict(user_client: ApiClient, flow: CreatedFlow) -> None:
    graph_id = flow.graph_id
    base_version = flow.saved["save_version"]
    save_flow(user_client, graph_id, base_version, python_nodes=[python_node_item(graph_id, "first_writer")])
    save_flow(
        user_client,
        graph_id,
        base_version,
        python_nodes=[python_node_item(graph_id, "second_writer")],
        expect=409,
    )

    reloaded = get_graph(user_client, graph_id)
    retried = save_flow(
        user_client,
        graph_id,
        reloaded["save_version"],
        python_nodes=[python_node_item(graph_id, "second_writer")],
    ).json()
    assert retried["save_version"] == reloaded["save_version"] + 1
    assert set(python_nodes_by_name(retried)) == {PYTHON_NODE_NAME, "first_writer", "second_writer"}


def test_a_save_from_a_version_ahead_of_the_flow_is_refused_too(user_client: ApiClient, flow: CreatedFlow) -> None:
    ahead = flow.saved["save_version"] + 5
    response = save_flow(
        user_client, flow.graph_id, ahead, python_nodes=[python_node_item(flow.graph_id, "never")], expect=None
    )
    envelope = assert_error(response, 409, CONFLICT_CODE)
    assert f"current_version: {flow.saved['save_version']}" in envelope["message"]
    assert "never" not in python_nodes_by_name(get_graph(user_client, flow.graph_id))


def test_simultaneous_saves_from_one_version_let_exactly_one_win(user_client: ApiClient, flow: CreatedFlow) -> None:
    graph_id = flow.graph_id
    base_version = flow.saved["save_version"]
    start_together = threading.Barrier(2)

    def save_named(node_name: str) -> int:
        start_together.wait(timeout=10)
        return save_flow(
            user_client, graph_id, base_version, python_nodes=[python_node_item(graph_id, node_name)], expect=None
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = sorted(executor.map(save_named, ["writer_a", "writer_b"]))

    assert statuses == [200, 409]
    stored = get_graph(user_client, graph_id)
    assert stored["save_version"] == base_version + 1
    assert len(set(python_nodes_by_name(stored)) & {"writer_a", "writer_b"}) == 1


# Updating the flow itself (name, description, ...) is guarded by the same version.


def test_updating_the_flow_needs_the_current_version_and_moves_it(user_client: ApiClient, flow: CreatedFlow) -> None:
    graph_id = flow.graph_id
    base_version = flow.saved["save_version"]
    renamed = f"e2e-save-lock-renamed-{unique_suffix()}"

    stale_rename = user_client.patch(
        f"/api/graphs/{graph_id}/", json={"name": renamed, "save_version": base_version - 1}, expect=None
    )
    assert_error(stale_rename, 409, CONFLICT_CODE)
    assert get_graph(user_client, graph_id)["name"] == flow.created["name"]

    updated = user_client.patch(f"/api/graphs/{graph_id}/", json={"name": renamed, "save_version": base_version}).json()
    assert updated["name"] == renamed
    assert updated["save_version"] == base_version + 1

    # A bulk save that loaded the flow before the rename is now stale.
    stale_save = save_flow(
        user_client, graph_id, base_version, python_nodes=[python_node_item(graph_id, "late")], expect=None
    )
    assert_error(stale_save, 409, CONFLICT_CODE)


def test_updating_the_flow_without_a_version_is_refused(user_client: ApiClient, flow: CreatedFlow) -> None:
    response = user_client.patch(f"/api/graphs/{flow.graph_id}/", json={"name": "no-version"}, expect=None)
    envelope = assert_error(response, 400, "invalid")
    assert "save_version" in envelope["message"]
    assert get_graph(user_client, flow.graph_id)["name"] == flow.created["name"]
