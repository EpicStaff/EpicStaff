"""Copy a flow: `POST /api/graphs/<id>/copy/` (optional `name`) -> 201 with the new flow.

Contract (src/django_app, tables/views/mixins.py `CopyActionMixin.copy`,
tables/services/copy_services/graph_copy_service.py `GraphCopyService`):
- the copy is a new flow of the same organization with the source's description, time to live and
  flow labels (labels are re-linked, never cloned); it starts at `save_version` 1 and has no
  versions or sessions of the source;
- every node is cloned with the same content under a new id, every edge is re-created between the
  new ids, so the copy runs like the source;
- names: `<name> #N` with the lowest free N from 2 (the source keeps its name; copying a copy
  continues the numbering), an explicit `name` in the body is used as it is while free;
- the copy's numbered nodes are renumbered 1..K in the source's number order (a gap left by a
  deleted node closes);
- copying needs `flows:create` (403 `permission_denied` without it); another organization's flow
  is a 404 `not_found`. The source is never changed.
"""

import pytest

from helpers.api import ApiClient, assert_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.flow_edits import get_graph, node_numbers, python_node_item, python_nodes_by_name, save_flow
from helpers.flows import assert_session_ended, create_flow, create_python_flow, run_flow_and_wait
from helpers.payloads import PYTHON_NODE_NAME, python_flow_save_payload

GRAPHS = "/api/graphs/"
RUN_TIMEOUT_SECONDS = 120
SOURCE_DESCRIPTION = "A flow that is copied."
SOURCE_TIME_TO_LIVE = 777


def copy_flow(client: ApiClient, flow_id: int, **body: object):
    return client.post(f"{GRAPHS}{flow_id}/copy/", json=body, expect=None)


def flow_names_starting_with(client: ApiClient, prefix: str) -> list[str]:
    listed = page_results(client.get(GRAPHS, params={"limit": 1000}).json())
    return sorted(flow["name"] for flow in listed if flow["name"].startswith(prefix))


@pytest.fixture(scope="module")
def flow_label(tools_client: ApiClient) -> dict:
    return tools_client.post("/api/labels/", json={"name": f"e2e-copy-label-{unique_suffix()}"}, expect=201).json()


@pytest.fixture(scope="module")
def source(tools_client: ApiClient, flow_label: dict) -> dict:
    """A labelled flow (Start -> Python -> End) with a description and a time to live, and one version."""
    name = f"e2e-copy-source-{unique_suffix()}"
    created = tools_client.post(
        GRAPHS,
        json={
            "name": name,
            "description": SOURCE_DESCRIPTION,
            "time_to_live": SOURCE_TIME_TO_LIVE,
            "label_ids": [flow_label["id"]],
        },
        expect=201,
    ).json()
    tools_client.post(
        f"{GRAPHS}{created['id']}/save/", json=python_flow_save_payload(created["id"], created["save_version"])
    )
    tools_client.post(
        "/api/graph-versions/", json={"graph_id": created["id"], "name": "source version"}, expect=201
    )
    return get_graph(tools_client, created["id"])


@pytest.fixture(scope="module")
def first_copy(tools_client: ApiClient, source: dict) -> dict:
    response = copy_flow(tools_client, source["id"])
    assert response.status_code == 201, response.text
    return response.json()


# Naming


def test_copies_are_numbered_from_2(tools_client: ApiClient, source: dict, first_copy: dict) -> None:
    assert first_copy["name"] == f"{source['name']} #2"
    assert first_copy["id"] != source["id"]
    second = copy_flow(tools_client, source["id"])
    assert second.status_code == 201, second.text
    assert second.json()["name"] == f"{source['name']} #3"


def test_a_copy_of_a_copy_takes_the_next_free_number(user_client: ApiClient) -> None:
    flow = create_python_flow(user_client, f"e2e-copy-chain-{unique_suffix()}")
    first = copy_flow(user_client, flow.graph_id).json()
    assert first["name"] == f"{flow.created['name']} #2"
    of_the_copy = copy_flow(user_client, first["id"]).json()
    # The suffix is replaced, not appended: the lowest free number of the same name.
    assert of_the_copy["name"] == f"{flow.created['name']} #3"


def test_an_explicit_name_is_used_while_free_and_numbered_when_taken(tools_client: ApiClient, source: dict) -> None:
    name = f"e2e-copy-named-{unique_suffix()}"
    first = copy_flow(tools_client, source["id"], name=name)
    assert first.status_code == 201, first.text
    assert first.json()["name"] == name
    second = copy_flow(tools_client, source["id"], name=name)
    assert second.json()["name"] == f"{name} #2"


# What the copy holds


def test_the_copy_has_the_sources_settings_and_labels(
    tools_client: ApiClient, source: dict, first_copy: dict, flow_label: dict
) -> None:
    copy = get_graph(tools_client, first_copy["id"])
    assert copy["description"] == SOURCE_DESCRIPTION
    assert copy["time_to_live"] == SOURCE_TIME_TO_LIVE
    # The same label rows, not clones.
    assert source["label_ids"] == [flow_label["id"]]
    assert copy["label_ids"] == source["label_ids"]


def test_nodes_and_edges_are_cloned_with_new_ids_and_the_same_content(
    tools_client: ApiClient, source: dict, first_copy: dict
) -> None:
    copy = get_graph(tools_client, first_copy["id"])
    [source_python] = source["python_node_list"]
    [copy_python] = copy["python_node_list"]
    assert copy_python["node_name"] == PYTHON_NODE_NAME == source_python["node_name"]
    for field in ("input_map", "output_variable_path"):
        assert copy_python[field] == source_python[field]
    # Compared as a whole: whatever fields the code block carries, the copy has the same.
    assert {key: value for key, value in copy_python["python_code"].items() if key not in ("id", "uuid")} == {
        key: value for key, value in source_python["python_code"].items() if key not in ("id", "uuid")
    }
    [source_start], [copy_start] = source["start_node_list"], copy["start_node_list"]
    [source_end], [copy_end] = source["end_node_list"], copy["end_node_list"]
    assert copy_start["variables"] == source_start["variables"]
    assert copy_end["output_map"] == source_end["output_map"]

    source_ids = {source_python["id"], source_start["id"], source_end["id"]}
    copy_ids = {copy_python["id"], copy_start["id"], copy_end["id"]}
    assert len(copy_ids) == 3 and copy_ids.isdisjoint(source_ids)
    copy_edges = {(edge["start_node_id"], edge["end_node_id"]) for edge in copy["edge_list"]}
    assert copy_edges == {(copy_start["id"], copy_python["id"]), (copy_python["id"], copy_end["id"])}


def test_the_copy_starts_fresh_and_saves_on_its_own(tools_client: ApiClient, source: dict) -> None:
    copy = get_graph(tools_client, copy_flow(tools_client, source["id"]).json()["id"])
    assert copy["save_version"] == 1
    versions = page_results(tools_client.get("/api/graph-versions/", params={"graph_id": copy["id"]}).json())
    assert versions == []
    saved = save_flow(
        tools_client, copy["id"], copy["save_version"], python_nodes=[python_node_item(copy["id"], "only_in_copy")]
    ).json()
    assert saved["save_version"] == 2
    # Independent: the source got neither the node nor the version bump.
    unchanged = get_graph(tools_client, source["id"])
    assert unchanged["save_version"] == source["save_version"]
    assert set(python_nodes_by_name(unchanged)) == {PYTHON_NODE_NAME}


def test_the_source_is_unchanged(tools_client: ApiClient, source: dict, first_copy: dict) -> None:
    unchanged = get_graph(tools_client, source["id"])
    assert unchanged["name"] == source["name"]
    assert unchanged["save_version"] == source["save_version"]
    assert [node["id"] for node in unchanged["python_node_list"]] == [node["id"] for node in source["python_node_list"]]
    assert unchanged["label_ids"] == source["label_ids"]


def test_copied_nodes_are_renumbered_from_1_in_the_sources_order(tools_client: ApiClient) -> None:
    flow = create_python_flow(tools_client, f"e2e-copy-numbers-{unique_suffix()}")
    graph_id = flow.graph_id
    with_extras = save_flow(
        tools_client,
        graph_id,
        flow.saved["save_version"],
        python_nodes=[python_node_item(graph_id, "gap"), python_node_item(graph_id, "tail")],
    ).json()
    assert node_numbers(with_extras) == {PYTHON_NODE_NAME: 1, "gap": 2, "tail": 3}
    gap = python_nodes_by_name(with_extras)["gap"]
    after_delete = save_flow(
        tools_client, graph_id, with_extras["save_version"], deleted_python_node_ids=[gap["id"]]
    ).json()
    assert node_numbers(after_delete) == {PYTHON_NODE_NAME: 1, "tail": 3}

    copy = get_graph(tools_client, copy_flow(tools_client, graph_id).json()["id"])
    # The gap closes, the order stays, and the copy's counter continues after the last number.
    assert node_numbers(copy) == {PYTHON_NODE_NAME: 1, "tail": 2}
    assert copy["node_number_seq"] == 2
    # The source keeps its numbers and its counter.
    assert get_graph(tools_client, graph_id)["node_number_seq"] == 3


# The copy runs


def test_the_copy_runs_to_the_same_result_as_flow_a(tools_client: ApiClient) -> None:
    flow = create_flow(
        tools_client, f"e2e-copy-run-{unique_suffix()}", python_flow_save_payload
    )
    copy = copy_flow(tools_client, flow.graph_id).json()
    run = run_flow_and_wait(tools_client, copy["id"], {"a": 2, "b": 3}, RUN_TIMEOUT_SECONDS)
    session = tools_client.get(f"/api/sessions/{run.session_id}/").json()
    assert_session_ended(tools_client, run.session_id, session["status"])
    assert session["status_data"]["variables"]["result"] == {"sum": 5}


# Permissions and isolation


def test_a_read_only_member_cannot_copy(
    tools_client: ApiClient, reader_client: ApiClient, source: dict, first_copy: dict
) -> None:
    names_before = flow_names_starting_with(tools_client, source["name"])
    assert_error(copy_flow(reader_client, source["id"]), 403, "permission_denied")
    assert flow_names_starting_with(tools_client, source["name"]) == names_before


def test_other_organization_cannot_copy_the_flow(
    other_org_superadmin_client: ApiClient, tools_client: ApiClient, source: dict, first_copy: dict
) -> None:
    names_before = flow_names_starting_with(tools_client, source["name"])
    assert_error(copy_flow(other_org_superadmin_client, source["id"]), 404, "not_found")
    assert flow_names_starting_with(tools_client, source["name"]) == names_before


def test_copying_a_missing_flow_is_a_404(tools_client: ApiClient, source: dict) -> None:
    missing_id = source["id"] + 1_000_000
    assert_error(copy_flow(tools_client, missing_id), 404, "not_found")
