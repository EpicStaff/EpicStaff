"""Copy-paste of nodes between flows: a partial export, then a partial import into the target flow.

Contract (src/django_app/tables/views/model_view_sets.py `partial_export_jobs` / `partial_import`,
import_export/services/partial_export_service.py and partial_import_service.py):
- `POST /api/graphs/<source>/partial-export-jobs/` takes node ids per list key (`python_node_list`,
  `task_node_list`, ...) and `edge_list` (edge ids) and queues an export job (202, flows export). Start
  and end nodes are not part of a bundle; an edge travels only when asked for;
- `POST /api/graphs/<target>/partial-import/` (multipart `file`) answers 200 `{content, summary}`.
  `content` holds the nodes and the edges between them under their new ids, in the shape of
  `GET /api/graphs/<id>/`, but nothing is written to the target: the client persists the nodes with
  the flow save. `summary` is the import summary of the dependencies, which follow the full import's
  reuse rules (an agent, tool, surface or LLM config the organization already holds is reused);
- the same nodes can be pasted again and again: each paste gets fresh ids.
"""

import uuid

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flow_edits import get_graph, python_node_item, python_nodes_by_name, save_flow
from helpers.flows import create_flow
from helpers.payloads import start_end_flow_save_payload
from helpers.transfer_flows import (
    AGENT_TYPE,
    LLM_CONFIG_TYPE,
    SURFACE_TYPE,
    TOOL_TYPE,
    DependencyFlow,
    build_dependency_flow,
    counts,
    import_file,
    run_export,
)

FIRST_NAME = "bundle_first"
SECOND_NAME = "bundle_second"
FIRST_CODE = 'def main(a):\n    return {"first": a + 1}'
SECOND_CODE = 'def main(first):\n    return {"second": first * 2}'


def two_python_nodes_payload(graph_id: int, save_version: int) -> dict:
    """Start -> first -> second -> End."""
    start_id, first_id, second_id, end_id = (str(uuid.uuid4()) for _ in range(4))
    return {
        "save_version": save_version,
        "start_node_list": [{"temp_id": start_id, "graph": graph_id, "variables": {}}],
        "python_node_list": [
            {
                "temp_id": first_id,
                "graph": graph_id,
                "node_name": FIRST_NAME,
                "input_map": {"a": "variables.a"},
                "output_variable_path": "variables.first",
                "python_code": {"code": FIRST_CODE, "entrypoint": "main", "libraries": []},
            },
            {
                "temp_id": second_id,
                "graph": graph_id,
                "node_name": SECOND_NAME,
                "input_map": {"first": "variables.first"},
                "output_variable_path": "variables.second",
                "python_code": {"code": SECOND_CODE, "entrypoint": "main", "libraries": []},
            },
        ],
        "end_node_list": [{"temp_id": end_id, "graph": graph_id, "output_map": {}}],
        "edge_list": [
            {"graph": graph_id, "start_temp_id": start_id, "end_temp_id": first_id},
            {"graph": graph_id, "start_temp_id": first_id, "end_temp_id": second_id},
            {"graph": graph_id, "start_temp_id": second_id, "end_temp_id": end_id},
        ],
    }


def partial_export(client: ApiClient, graph_id: int, body: dict) -> bytes:
    return run_export(client, f"/api/graphs/{graph_id}/partial-export-jobs/", body).archive


def partial_import(client: ApiClient, graph_id: int, archive: bytes) -> dict:
    return import_file(client, f"/api/graphs/{graph_id}/partial-import/", archive).json()


def reference_id(value: object) -> object:
    """A reference field as an id, whether the read serializer nests it or not."""
    return value["id"] if isinstance(value, dict) else value


@pytest.fixture(scope="module")
def source_flow(superadmin_client: ApiClient) -> dict:
    return create_flow(superadmin_client, f"e2e-bundle-source-{unique_suffix()}", two_python_nodes_payload).saved


@pytest.fixture
def target_flow(superadmin_client: ApiClient) -> dict:
    return create_flow(superadmin_client, f"e2e-bundle-target-{unique_suffix()}", start_end_flow_save_payload).saved


def test_pasted_nodes_arrive_with_new_ids_the_same_content_and_their_edge(
    superadmin_client: ApiClient, source_flow: dict, target_flow: dict
) -> None:
    source_nodes = python_nodes_by_name(source_flow)
    first, second = source_nodes[FIRST_NAME], source_nodes[SECOND_NAME]
    [between] = [
        edge
        for edge in source_flow["edge_list"]
        if (edge["start_node_id"], edge["end_node_id"]) == (first["id"], second["id"])
    ]
    archive = partial_export(
        superadmin_client,
        source_flow["id"],
        {"python_node_list": [first["id"], second["id"]], "edge_list": [between["id"]]},
    )

    pasted = partial_import(superadmin_client, target_flow["id"], archive)

    content = pasted["content"]
    pasted_nodes = {node["node_name"]: node for node in content["python_node_list"]}
    assert set(pasted_nodes) == {FIRST_NAME, SECOND_NAME}
    assert {node["id"] for node in pasted_nodes.values()}.isdisjoint({first["id"], second["id"]})
    assert pasted_nodes[FIRST_NAME]["python_code"]["code"] == FIRST_CODE
    assert pasted_nodes[SECOND_NAME]["python_code"]["code"] == SECOND_CODE
    assert pasted_nodes[FIRST_NAME]["input_map"] == first["input_map"]
    assert pasted_nodes[SECOND_NAME]["output_variable_path"] == second["output_variable_path"]
    [pasted_edge] = content["edge_list"]
    assert (pasted_edge["start_node_id"], pasted_edge["end_node_id"]) == (
        pasted_nodes[FIRST_NAME]["id"],
        pasted_nodes[SECOND_NAME]["id"],
    )
    # Start and end nodes never travel, and nothing has been written to the target yet.
    assert not content["start_node_list"] and not content["end_node_list"]
    assert not get_graph(superadmin_client, target_flow["id"])["python_node_list"]


def test_the_flow_save_persists_the_pasted_nodes_as_new_rows(
    superadmin_client: ApiClient, source_flow: dict, target_flow: dict
) -> None:
    first = python_nodes_by_name(source_flow)[FIRST_NAME]
    archive = partial_export(superadmin_client, source_flow["id"], {"python_node_list": [first["id"]]})
    [pasted] = partial_import(superadmin_client, target_flow["id"], archive)["content"]["python_node_list"]

    save_flow(
        superadmin_client,
        target_flow["id"],
        get_graph(superadmin_client, target_flow["id"])["save_version"],
        python_nodes=[
            python_node_item(
                target_flow["id"],
                pasted["node_name"],
                input_map=pasted["input_map"],
                output_variable_path=pasted["output_variable_path"],
                python_code={"code": pasted["python_code"]["code"], "entrypoint": "main", "libraries": []},
            )
        ],
    )

    stored = python_nodes_by_name(get_graph(superadmin_client, target_flow["id"]))[FIRST_NAME]
    assert stored["id"] != first["id"]
    assert stored["python_code"]["code"] == FIRST_CODE
    assert stored["input_map"] == first["input_map"]
    # The source is untouched.
    assert python_nodes_by_name(get_graph(superadmin_client, source_flow["id"]))[FIRST_NAME]["id"] == first["id"]


def test_pasting_the_same_nodes_twice_gives_fresh_ids_each_time(
    superadmin_client: ApiClient, source_flow: dict, target_flow: dict
) -> None:
    first = python_nodes_by_name(source_flow)[FIRST_NAME]
    archive = partial_export(superadmin_client, source_flow["id"], {"python_node_list": [first["id"]]})

    [one_node] = partial_import(superadmin_client, target_flow["id"], archive)["content"]["python_node_list"]
    [two_node] = partial_import(superadmin_client, target_flow["id"], archive)["content"]["python_node_list"]

    assert one_node["id"] != two_node["id"]
    if "uuid" in one_node:
        assert len({one_node["uuid"], two_node["uuid"], first["uuid"]}) == 3


def test_pasted_agent_task_reuses_the_dependencies_the_organization_holds(
    superadmin_client: ApiClient, e2e_llm_config: dict, target_flow: dict
) -> None:
    dependency_flow: DependencyFlow = build_dependency_flow(superadmin_client, e2e_llm_config)
    archive = partial_export(
        superadmin_client,
        dependency_flow.flow.graph_id,
        {"task_node_list": [dependency_flow.task_node_id]},
    )

    pasted = partial_import(superadmin_client, target_flow["id"], archive)

    summary = pasted["summary"]
    for entity_type in (AGENT_TYPE, TOOL_TYPE, SURFACE_TYPE, LLM_CONFIG_TYPE):
        assert counts(summary, entity_type) == (0, 1), (entity_type, summary.get(entity_type))
    [task_node] = pasted["content"]["task_node_list"]
    assert task_node["id"] != dependency_flow.task_node_id
    assert reference_id(task_node["agent_definition"]) == dependency_flow.agent["id"]
    assert [reference_id(surface) for surface in task_node["surface_list"]] == [dependency_flow.surface["id"]]
