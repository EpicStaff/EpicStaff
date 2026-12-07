"""Small edits to a saved flow through the bulk save, shared by the flow save, version and copy tests.

A flow's content is written by `POST /api/graphs/<id>/save/` (see helpers/payloads.py for whole
flows). These helpers add and delete single Python nodes, which is all the save-lock, node-number,
version and copy tests need, and read the flow back by node name.
"""

import uuid

import httpx

from helpers.api import ApiClient
from helpers.payloads import PYTHON_SUM_CODE


def python_node_item(graph_id: int, node_name: str, **extra: object) -> dict:
    """A new Python node for `python_node_list` (no edges: the node stays unconnected)."""
    item = {
        "temp_id": str(uuid.uuid4()),
        "graph": graph_id,
        "node_name": node_name,
        "input_map": {"a": "variables.a", "b": "variables.b"},
        "output_variable_path": f"variables.{node_name}",
        "python_code": {"code": PYTHON_SUM_CODE, "entrypoint": "main", "libraries": []},
    }
    item.update(extra)
    return item


def save_flow(
    client: ApiClient,
    graph_id: int,
    save_version: int,
    *,
    python_nodes: list[dict] | None = None,
    deleted_python_node_ids: list[int] | None = None,
    expect: int | None = 200,
) -> httpx.Response:
    """`POST /api/graphs/<id>/save/` with new Python nodes and/or Python nodes to delete."""
    body: dict = {"save_version": save_version, "python_node_list": python_nodes or []}
    if deleted_python_node_ids:
        body["deleted"] = {"python_node_ids": deleted_python_node_ids}
    return client.post(f"/api/graphs/{graph_id}/save/", json=body, expect=expect)


def get_graph(client: ApiClient, graph_id: int) -> dict:
    return client.get(f"/api/graphs/{graph_id}/").json()


def python_nodes_by_name(graph: dict) -> dict[str, dict]:
    return {node["node_name"]: node for node in graph["python_node_list"]}


def node_numbers(graph: dict) -> dict[str, int]:
    """`node_name -> node_number` of the flow's Python nodes."""
    return {name: node["node_number"] for name, node in python_nodes_by_name(graph).items()}
