"""Flow versions: named snapshots of a flow, listed, previewed, restored and turned into a new flow.

Contract (src/django_app, `GraphVersionViewSet` in tables/views/model_view_sets.py,
tables/graph_versioning/services.py `GraphVersioningService`):
- a bulk save never creates a version; one is made by `POST /api/graph-versions/` (`graph_id`,
  `name`, optional `description`) or as the auto-backup of a restore, and an import stores one;
- a version is `{id, graph_id, name, description, created_at}`; the list (`?graph_id=`, newest
  first) and the detail carry no snapshot; `PATCH` renames it; `DELETE` removes it from the list
  (`/all/` still shows it);
- `GET /<id>/preview/` is the only read of the content: `{snapshot, warnings, node_authorship,
  resolved_secrets}`, nothing written. There is no server-side diff between versions;
- `POST /<id>/restore/` takes the flow's current `save_version` (409 `graph_version_conflict` when
  stale, 400 when missing), replaces every node and edge with the snapshot's and the flow's
  scalars (name, ...) with the stored ones, and answers `{restored, graph_id, warnings,
  auto_backup_version_id}`. Restored nodes keep their uuid and "#N" number and the number counter
  is not lowered. `?backup=true` first stores the current state as a version named
  `Before restore to '<name>'`, which can be restored in turn;
- `POST /<id>/create-graph/` makes an independent flow from the snapshot (201 `{created, graph_id,
  warnings}`), with no versions of its own;
- another organization sees none of it (404 `not_found`), a read-only member may list but not
  create or restore (403 `permission_denied`).
"""

import json
import pytest

from helpers.api import ApiClient, assert_error, assert_field_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.flow_edits import get_graph, node_numbers, python_node_item, python_nodes_by_name, save_flow
from helpers.flows import (
    CreatedFlow,
    assert_session_ended,
    create_python_flow,
    run_flow_and_wait,
    wait_for_graph_end,
)
from helpers.payloads import PYTHON_NODE_NAME, PYTHON_SUM_CODE

VERSIONS = "/api/graph-versions/"
RUN_TIMEOUT_SECONDS = 120
MESSAGES_TIMEOUT_SECONDS = 30
CONFLICT_CODE = "graph_version_conflict"


def create_version(client: ApiClient, graph_id: int, name: str, **body: object) -> dict:
    return client.post(VERSIONS, json={"graph_id": graph_id, "name": name, **body}, expect=201).json()


def versions_of(client: ApiClient, graph_id: int) -> list[dict]:
    return page_results(client.get(VERSIONS, params={"graph_id": graph_id, "limit": 1000}).json())


def restore(client: ApiClient, version: dict, save_version: int, *, backup: bool = False, expect: int | None = 200):
    return client.post(
        f"{VERSIONS}{version['id']}/restore/",
        params={"backup": "true"} if backup else None,
        json={"save_version": save_version},
        expect=expect,
    )


@pytest.fixture
def flow(user_client: ApiClient) -> CreatedFlow:
    return create_python_flow(user_client, f"e2e-versions-{unique_suffix()}")


@pytest.fixture
def versioned_flow(user_client: ApiClient, flow: CreatedFlow) -> tuple[CreatedFlow, dict]:
    """A flow and a version of it, taken right after its first save."""
    return flow, create_version(user_client, flow.graph_id, "first state", description="The flow as built.")


# Creating, listing, reading, renaming, deleting


def test_a_save_does_not_create_a_version(user_client: ApiClient, flow: CreatedFlow) -> None:
    save_flow(
        user_client, flow.graph_id, flow.saved["save_version"], python_nodes=[python_node_item(flow.graph_id, "more")]
    )
    assert versions_of(user_client, flow.graph_id) == []


def test_a_version_is_created_listed_read_and_renamed(
    user_client: ApiClient, versioned_flow: tuple[CreatedFlow, dict]
) -> None:
    flow, version = versioned_flow
    assert set(version) == {"id", "graph_id", "name", "description", "created_at"}
    assert version["graph_id"] == flow.graph_id
    assert version["name"] == "first state"
    assert version["description"] == "The flow as built."

    second = create_version(user_client, flow.graph_id, "second state")
    assert second["description"] == ""
    listed = versions_of(user_client, flow.graph_id)
    # Newest first, and no snapshot in the list.
    assert [row["id"] for row in listed] == [second["id"], version["id"]]
    assert all("snapshot" not in row for row in listed)
    assert user_client.get(f"{VERSIONS}{version['id']}/").json() == version

    renamed = user_client.patch(
        f"{VERSIONS}{version['id']}/", json={"name": "renamed state", "description": "Now described."}
    ).json()
    assert (renamed["name"], renamed["description"]) == ("renamed state", "Now described.")
    assert user_client.get(f"{VERSIONS}{version['id']}/").json()["name"] == "renamed state"


def test_a_version_needs_a_name_and_a_flow(user_client: ApiClient, flow: CreatedFlow) -> None:
    assert_field_error(user_client.post(VERSIONS, json={"graph_id": flow.graph_id}, expect=None), 400, "name", "required")
    assert_field_error(user_client.post(VERSIONS, json={"name": "no flow"}, expect=None), 400, "graph_id", "required")
    assert versions_of(user_client, flow.graph_id) == []


def test_a_deleted_version_leaves_the_list_but_stays_in_all(
    user_client: ApiClient, versioned_flow: tuple[CreatedFlow, dict]
) -> None:
    flow, version = versioned_flow
    user_client.delete(f"{VERSIONS}{version['id']}/", expect=204)
    assert versions_of(user_client, flow.graph_id) == []
    assert_error(user_client.get(f"{VERSIONS}{version['id']}/", expect=None), 404, "not_found")
    everything = page_results(user_client.get(f"{VERSIONS}all/", params={"graph_id": flow.graph_id}).json())
    assert [row["id"] for row in everything] == [version["id"]]


# Preview


def test_preview_returns_the_snapshot_and_writes_nothing(
    user_client: ApiClient, versioned_flow: tuple[CreatedFlow, dict]
) -> None:
    flow, version = versioned_flow
    later_node = python_node_item(flow.graph_id, "added_after_version")
    save_flow(user_client, flow.graph_id, flow.saved["save_version"], python_nodes=[later_node])
    graph_before = get_graph(user_client, flow.graph_id)
    versions_before = versions_of(user_client, flow.graph_id)

    preview = user_client.get(f"{VERSIONS}{version['id']}/preview/").json()
    assert set(preview) == {"snapshot", "warnings", "node_authorship", "resolved_secrets"}
    assert preview["warnings"] == []
    assert preview["snapshot"]["name"] == flow.created["name"]
    # The snapshot is the flow as versioned: it has the original Python node, not the later one.
    snapshot_text = json.dumps(preview["snapshot"]["nodes"])
    assert PYTHON_NODE_NAME in snapshot_text
    # Searched in JSON text, so the code is JSON-escaped the same way (newlines as \n).
    assert json.dumps(PYTHON_SUM_CODE)[1:-1] in snapshot_text
    assert "added_after_version" not in snapshot_text
    assert get_graph(user_client, flow.graph_id) == graph_before
    assert versions_of(user_client, flow.graph_id) == versions_before


# Restore


def test_restore_brings_back_the_versioned_content_and_keeps_numbers(
    user_client: ApiClient, versioned_flow: tuple[CreatedFlow, dict]
) -> None:
    flow, version = versioned_flow
    graph_id = flow.graph_id
    [original] = flow.saved["python_node_list"]
    edited = save_flow(
        user_client, graph_id, flow.saved["save_version"], python_nodes=[python_node_item(graph_id, "added_later")]
    ).json()
    renamed = f"e2e-versions-renamed-{unique_suffix()}"
    edited = user_client.patch(
        f"/api/graphs/{graph_id}/", json={"name": renamed, "save_version": edited["save_version"]}
    ).json()
    assert node_numbers(edited) == {PYTHON_NODE_NAME: 1, "added_later": 2}

    result = restore(user_client, version, edited["save_version"]).json()
    assert result["restored"] is True
    assert result["graph_id"] == graph_id
    assert result["warnings"] == []
    assert result["auto_backup_version_id"] is None

    restored = get_graph(user_client, graph_id)
    assert restored["name"] == flow.created["name"]
    assert restored["save_version"] > edited["save_version"]
    [restored_node] = restored["python_node_list"]
    assert restored_node["node_name"] == PYTHON_NODE_NAME
    assert restored_node["python_code"]["code"] == PYTHON_SUM_CODE
    assert restored_node["node_number"] == original["node_number"]
    assert restored_node["uuid"] == original["uuid"]
    # The wiring is back too: Start -> Python -> End between the restored nodes.
    [start_node] = restored["start_node_list"]
    [end_node] = restored["end_node_list"]
    edges = {(edge["start_node_id"], edge["end_node_id"]) for edge in restored["edge_list"]}
    assert edges == {(start_node["id"], restored_node["id"]), (restored_node["id"], end_node["id"])}
    # The counter is not lowered: the number the removed node held is not issued again.
    assert restored["node_number_seq"] == edited["node_number_seq"] == 2
    after = save_flow(
        user_client, graph_id, restored["save_version"], python_nodes=[python_node_item(graph_id, "after_restore")]
    ).json()
    assert node_numbers(after)["after_restore"] == 3
    # Restoring wrote no version of its own.
    assert [row["id"] for row in versions_of(user_client, graph_id)] == [version["id"]]


def test_a_restored_flow_still_runs(user_client: ApiClient, versioned_flow: tuple[CreatedFlow, dict]) -> None:
    flow, version = versioned_flow
    graph_id = flow.graph_id
    edited = save_flow(
        user_client, graph_id, flow.saved["save_version"], python_nodes=[python_node_item(graph_id, "added_later")]
    ).json()
    restore(user_client, version, edited["save_version"])

    run = run_flow_and_wait(user_client, graph_id, {"a": 2, "b": 3}, RUN_TIMEOUT_SECONDS)
    session = user_client.get(f"/api/sessions/{run.session_id}/").json()
    assert_session_ended(user_client, run.session_id, session["status"])
    wait_for_graph_end(user_client, run.session_id, MESSAGES_TIMEOUT_SECONDS)
    assert session["status_data"]["variables"]["result"] == {"sum": 5}


def test_restore_with_backup_stores_the_current_state_as_a_restorable_version(
    user_client: ApiClient, versioned_flow: tuple[CreatedFlow, dict]
) -> None:
    flow, version = versioned_flow
    graph_id = flow.graph_id
    edited = save_flow(
        user_client, graph_id, flow.saved["save_version"], python_nodes=[python_node_item(graph_id, "added_later")]
    ).json()

    result = restore(user_client, version, edited["save_version"], backup=True).json()
    backup_id = result["auto_backup_version_id"]
    assert isinstance(backup_id, int)
    [backup] = [row for row in versions_of(user_client, graph_id) if row["id"] == backup_id]
    assert backup["name"] == "Before restore to 'first state'"
    assert str(version["id"]) in backup["description"]
    assert set(python_nodes_by_name(get_graph(user_client, graph_id))) == {PYTHON_NODE_NAME}

    # The backup holds the edited state: restoring it brings the later node back.
    current = get_graph(user_client, graph_id)["save_version"]
    restore(user_client, backup, current)
    assert set(python_nodes_by_name(get_graph(user_client, graph_id))) == {PYTHON_NODE_NAME, "added_later"}


def test_restore_from_a_stale_save_version_is_refused_and_changes_nothing(
    user_client: ApiClient, versioned_flow: tuple[CreatedFlow, dict]
) -> None:
    flow, version = versioned_flow
    graph_id = flow.graph_id
    edited = save_flow(
        user_client, graph_id, flow.saved["save_version"], python_nodes=[python_node_item(graph_id, "added_later")]
    ).json()

    stale = restore(user_client, version, flow.saved["save_version"], backup=True, expect=None)
    error = assert_error(stale, 409, CONFLICT_CODE)
    assert error["context"]["current_version"] == edited["save_version"]
    unchanged = get_graph(user_client, graph_id)
    assert unchanged["save_version"] == edited["save_version"]
    assert set(python_nodes_by_name(unchanged)) == {PYTHON_NODE_NAME, "added_later"}
    # The refused restore left no auto-backup behind.
    assert [row["id"] for row in versions_of(user_client, graph_id)] == [version["id"]]

    missing = user_client.post(f"{VERSIONS}{version['id']}/restore/", json={}, expect=None)
    assert_field_error(missing, 400, "save_version", "required")


# Create a flow from a version


def test_create_graph_makes_an_independent_flow_from_the_snapshot(
    user_client: ApiClient, versioned_flow: tuple[CreatedFlow, dict]
) -> None:
    flow, version = versioned_flow
    graph_id = flow.graph_id
    save_flow(
        user_client, graph_id, flow.saved["save_version"], python_nodes=[python_node_item(graph_id, "added_later")]
    )

    created = user_client.post(f"{VERSIONS}{version['id']}/create-graph/", expect=201).json()
    assert created["created"] is True
    assert created["warnings"] == []
    new_graph_id = created["graph_id"]
    assert new_graph_id != graph_id

    new_graph = get_graph(user_client, new_graph_id)
    assert list(python_nodes_by_name(new_graph)) == [PYTHON_NODE_NAME]
    assert len(new_graph["edge_list"]) == 2
    assert versions_of(user_client, new_graph_id) == []
    # The source keeps its later node and its version.
    assert set(python_nodes_by_name(get_graph(user_client, graph_id))) == {PYTHON_NODE_NAME, "added_later"}
    assert [row["id"] for row in versions_of(user_client, graph_id)] == [version["id"]]


# Isolation and permissions


def test_other_organization_sees_no_version(
    other_org_superadmin_client: ApiClient, versioned_flow: tuple[CreatedFlow, dict]
) -> None:
    flow, version = versioned_flow
    foreign = other_org_superadmin_client
    path = f"{VERSIONS}{version['id']}/"
    assert versions_of(foreign, flow.graph_id) == []
    assert_error(foreign.get(path, expect=None), 404, "not_found")
    assert_error(foreign.get(f"{path}preview/", expect=None), 404, "not_found")
    assert_error(foreign.patch(path, json={"name": "stolen"}, expect=None), 404, "not_found")
    assert_error(foreign.delete(path, expect=None), 404, "not_found")
    assert_error(restore(foreign, version, flow.saved["save_version"], expect=None), 404, "not_found")
    assert_error(foreign.post(f"{path}create-graph/", expect=None), 404, "not_found")
    assert_error(
        foreign.post(VERSIONS, json={"graph_id": flow.graph_id, "name": "foreign"}, expect=None), 404, "not_found"
    )


def test_a_read_only_member_may_list_but_not_create_or_restore(
    user_client: ApiClient, reader_client: ApiClient, versioned_flow: tuple[CreatedFlow, dict]
) -> None:
    flow, version = versioned_flow
    assert [row["id"] for row in versions_of(reader_client, flow.graph_id)] == [version["id"]]
    refused_create = reader_client.post(VERSIONS, json={"graph_id": flow.graph_id, "name": "no"}, expect=None)
    assert_error(refused_create, 403, "permission_denied")
    assert_error(restore(reader_client, version, flow.saved["save_version"], expect=None), 403, "permission_denied")
    assert get_graph(user_client, flow.graph_id)["save_version"] == flow.saved["save_version"]
