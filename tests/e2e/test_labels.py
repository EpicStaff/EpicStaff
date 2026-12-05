"""Labels, agent groups and saved filter presets.

Three independent label trees share one table and are told apart by the endpoint that creates
them (src/django_app/tables/models/label_models.py):
- `/api/labels/` flow labels (nestable), attached to flows as `label_ids`, and the only list that
  filters by label on the server (`GET /api/graphs/?label_id=`, which includes the label's
  descendants);
- `/api/tool-labels/` tool labels (nestable), attached to python tools and MCP tools as `labels`;
- `/api/agent-labels/` agent groups (flat), set as the `group` of an agent or of a shared surface.
Deleting a label detaches it everywhere. A saved filter preset (`/api/tool-filter-presets/`,
`/api/flow-filter-presets/`) is a name and a `filter_body` (which may list label ids), private to
its author. The tool and agent lists do not filter by label on the server: the app filters
client-side with the label ids a preset holds, so no test here asks the server to.
"""

import pytest

from helpers.api import ApiClient, assert_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.mcp_tools import create_mcp_tool
from helpers.python_tools import create_python_tool, create_surface

FLOW_LABELS = "/api/labels/"
TOOL_LABELS = "/api/tool-labels/"
AGENT_LABELS = "/api/agent-labels/"
ALL_LABEL_PATHS = [FLOW_LABELS, TOOL_LABELS, AGENT_LABELS]


def create_label(client: ApiClient, path: str, name: str | None = None, parent: int | None = None) -> dict:
    body: dict = {"name": name or f"e2e-label-{unique_suffix()}"}
    if parent is not None:
        body["parent"] = parent
    return client.post(path, json=body, expect=201).json()


def label_path(base: str, label: dict) -> str:
    return f"{base}{label['id']}/"


def ids_in(client: ApiClient, path: str, **params: object) -> set[int]:
    return {label["id"] for label in page_results(client.get(path, params={"limit": 1000, **params}).json())}


def create_flow(client: ApiClient, label_ids: list[int]) -> dict:
    return client.post(
        "/api/graphs/",
        json={"name": f"e2e-labelled-flow-{unique_suffix()}", "time_to_live": 600, "label_ids": label_ids},
        expect=201,
    ).json()


# Creating, nesting, renaming


def test_label_is_created_and_nested_with_a_path(tools_client: ApiClient) -> None:
    parent = create_label(tools_client, TOOL_LABELS)
    child = create_label(tools_client, TOOL_LABELS, name="child", parent=parent["id"])
    assert parent["parent"] is None
    assert child["parent"] == parent["id"]
    assert child["full_path"] == f"{parent['name']}/child"
    listed = page_results(tools_client.get(TOOL_LABELS, params={"name": "child", "limit": 1000}).json())
    assert child["id"] in {label["id"] for label in listed}


def test_label_name_is_unique_per_level(tools_client: ApiClient) -> None:
    parent = create_label(tools_client, TOOL_LABELS)
    other_parent = create_label(tools_client, TOOL_LABELS)
    create_label(tools_client, TOOL_LABELS, name="same", parent=parent["id"])
    duplicate = tools_client.post(TOOL_LABELS, json={"name": "same", "parent": parent["id"]}, expect=None)
    assert_error(duplicate, 400, "invalid")
    # The same name under another parent, and at the top level, are different labels.
    create_label(tools_client, TOOL_LABELS, name="same", parent=other_parent["id"])
    top = create_label(tools_client, TOOL_LABELS)
    assert_error(tools_client.post(TOOL_LABELS, json={"name": top["name"]}, expect=None), 400, "invalid")


def test_label_cannot_become_its_own_ancestor(tools_client: ApiClient) -> None:
    parent = create_label(tools_client, TOOL_LABELS)
    child = create_label(tools_client, TOOL_LABELS, parent=parent["id"])
    own_parent = tools_client.patch(label_path(TOOL_LABELS, parent), json={"parent": parent["id"]}, expect=None)
    assert_error(own_parent, 400, "invalid")
    loop = tools_client.patch(label_path(TOOL_LABELS, parent), json={"parent": child["id"]}, expect=None)
    assert_error(loop, 400, "invalid")


def test_trees_are_separate(tools_client: ApiClient) -> None:
    name = f"shared-name-{unique_suffix()}"
    flow_label = create_label(tools_client, FLOW_LABELS, name=name)
    tool_label = create_label(tools_client, TOOL_LABELS, name=name)
    group = create_label(tools_client, AGENT_LABELS, name=name)
    assert len({flow_label["id"], tool_label["id"], group["id"]}) == 3
    assert ids_in(tools_client, FLOW_LABELS, name=name) == {flow_label["id"]}
    assert ids_in(tools_client, TOOL_LABELS, name=name) == {tool_label["id"]}
    assert ids_in(tools_client, AGENT_LABELS, name=name) == {group["id"]}
    # A label of one tree is not found through another tree's endpoint.
    assert_error(tools_client.get(label_path(TOOL_LABELS, flow_label), expect=None), 404, "not_found")


def test_a_parent_must_come_from_the_same_tree(tools_client: ApiClient) -> None:
    flow_label = create_label(tools_client, FLOW_LABELS)
    body = {"name": f"e2e-{unique_suffix()}", "parent": flow_label["id"]}
    response = tools_client.post(TOOL_LABELS, json=body, expect=None)
    assert_error(response, 400, "invalid")


def test_agent_groups_are_flat(tools_client: ApiClient) -> None:
    group = create_label(tools_client, AGENT_LABELS)
    body = {"name": f"e2e-{unique_suffix()}", "parent": group["id"]}
    response = tools_client.post(AGENT_LABELS, json=body, expect=None)
    envelope = assert_error(response, 400, "invalid")
    assert "nested" in envelope["message"]


# Tool labels on tools


def test_tool_labels_attach_to_python_and_mcp_tools(tools_client: ApiClient) -> None:
    label = create_label(tools_client, TOOL_LABELS)
    other = create_label(tools_client, TOOL_LABELS)
    python_tool = create_python_tool(tools_client, labels=[label["id"]])
    mcp_tool = create_mcp_tool(tools_client)
    assert python_tool["labels"] == [label["id"]]
    both = {"labels": [label["id"], other["id"]]}
    mcp_tool = tools_client.patch(f"/api/mcp-tools/{mcp_tool['id']}/", json=both).json()
    assert set(mcp_tool["labels"]) == {label["id"], other["id"]}
    python_path = f"/api/python-code-tool/{python_tool['id']}/"
    retagged = tools_client.patch(python_path, json={"labels": [other["id"]]}).json()
    assert retagged["labels"] == [other["id"]]
    assert tools_client.get(python_path).json()["labels"] == [other["id"]]


def test_a_flow_label_cannot_be_attached_to_a_tool(tools_client: ApiClient) -> None:
    flow_label = create_label(tools_client, FLOW_LABELS)
    response = tools_client.post(
        "/api/python-code-tool/",
        json={
            "name": f"e2e-tool-{unique_suffix()}",
            "description": "d",
            "variables": [],
            "python_code": {"code": "def main():\n    return 1\n", "entrypoint": "main"},
            "labels": [flow_label["id"]],
        },
        expect=None,
    )
    assert_error(response, 400, "invalid")


def test_renaming_a_label_keeps_it_attached(tools_client: ApiClient) -> None:
    label = create_label(tools_client, TOOL_LABELS)
    tool = create_python_tool(tools_client, labels=[label["id"]])
    new_name = f"renamed-{unique_suffix()}"
    renamed = tools_client.patch(label_path(TOOL_LABELS, label), json={"name": new_name}).json()
    assert (renamed["id"], renamed["name"]) == (label["id"], new_name)
    assert ids_in(tools_client, TOOL_LABELS, name=new_name) == {label["id"]}
    assert tools_client.get(f"/api/python-code-tool/{tool['id']}/").json()["labels"] == [label["id"]]


def test_renaming_onto_an_existing_name_is_refused(tools_client: ApiClient) -> None:
    taken = create_label(tools_client, TOOL_LABELS)
    label = create_label(tools_client, TOOL_LABELS)
    response = tools_client.patch(label_path(TOOL_LABELS, label), json={"name": taken["name"]}, expect=None)
    assert_error(response, 400, "invalid")


def test_deleting_a_tool_label_detaches_it_and_its_children(tools_client: ApiClient) -> None:
    parent = create_label(tools_client, TOOL_LABELS)
    child = create_label(tools_client, TOOL_LABELS, parent=parent["id"])
    on_parent = create_python_tool(tools_client, labels=[parent["id"]])
    on_child = create_python_tool(tools_client, labels=[child["id"]])
    tools_client.delete(label_path(TOOL_LABELS, parent), expect=204)
    assert_error(tools_client.get(label_path(TOOL_LABELS, parent), expect=None), 404, "not_found")
    assert_error(tools_client.get(label_path(TOOL_LABELS, child), expect=None), 404, "not_found")
    for tool in (on_parent, on_child):
        assert tools_client.get(f"/api/python-code-tool/{tool['id']}/").json()["labels"] == []


# Flow labels and the server-side filter


def test_flows_are_filtered_by_label_including_descendants(tools_client: ApiClient) -> None:
    parent = create_label(tools_client, FLOW_LABELS)
    child = create_label(tools_client, FLOW_LABELS, parent=parent["id"])
    unrelated = create_label(tools_client, FLOW_LABELS)
    on_parent = create_flow(tools_client, [parent["id"]])
    on_child = create_flow(tools_client, [child["id"]])
    on_unrelated = create_flow(tools_client, [unrelated["id"]])

    def flow_ids(**params: object) -> set[int]:
        return {flow["id"] for flow in page_results(tools_client.get("/api/graphs/", params=params).json())}

    assert flow_ids(label_id=child["id"]) == {on_child["id"]}
    assert flow_ids(label_id=parent["id"]) == {on_parent["id"], on_child["id"]}
    assert flow_ids(label_id=[child["id"], unrelated["id"]]) == {on_child["id"], on_unrelated["id"]}
    assert on_child["label_ids"] == [child["id"]]


def test_deleting_a_flow_label_detaches_it_from_flows(tools_client: ApiClient) -> None:
    label = create_label(tools_client, FLOW_LABELS)
    flow = create_flow(tools_client, [label["id"]])
    tools_client.delete(label_path(FLOW_LABELS, label), expect=204)
    assert tools_client.get(f"/api/graphs/{flow['id']}/").json()["label_ids"] == []


# Agent groups on agents and shared surfaces


def test_agent_group_is_set_on_agents_and_shared_surfaces(tools_client: ApiClient) -> None:
    group = create_label(tools_client, AGENT_LABELS)
    agent = tools_client.post(
        "/api/agent-definitions/",
        json={"name": f"e2e-grouped-agent-{unique_suffix()}", "group": group["id"]},
        expect=201,
    ).json()
    assert agent["group"] == group["id"]
    surface = create_surface(tools_client, group=group["id"])
    assert surface["group"] == group["id"]
    tools_client.patch(label_path(AGENT_LABELS, group), json={"name": f"renamed-{unique_suffix()}"})
    assert tools_client.get(f"/api/agent-definitions/{agent['id']}/").json()["group"] == group["id"]
    assert tools_client.get(f"/api/surfaces/{surface['id']}/").json()["group"] == group["id"]


def test_deleting_an_agent_group_ungroups_agents_and_surfaces(tools_client: ApiClient) -> None:
    group = create_label(tools_client, AGENT_LABELS)
    agent = tools_client.post(
        "/api/agent-definitions/",
        json={"name": f"e2e-grouped-agent-{unique_suffix()}", "group": group["id"]},
        expect=201,
    ).json()
    surface = create_surface(tools_client, group=group["id"])
    tools_client.delete(label_path(AGENT_LABELS, group), expect=204)
    assert tools_client.get(f"/api/agent-definitions/{agent['id']}/").json()["group"] is None
    assert tools_client.get(f"/api/surfaces/{surface['id']}/").json()["group"] is None


def test_an_agents_own_surface_cannot_be_grouped(tools_client: ApiClient, tool_agent: dict) -> None:
    group = create_label(tools_client, AGENT_LABELS)
    response = tools_client.post(
        "/api/surfaces/",
        json={"name": f"e2e-owned-{unique_suffix()}", "owner_agent": tool_agent["id"], "group": group["id"]},
        expect=None,
    )
    envelope = assert_error(response, 400, "surface_invalid")
    assert "group" in envelope["message"]


def test_a_tool_label_is_not_an_agent_group(tools_client: ApiClient) -> None:
    tool_label = create_label(tools_client, TOOL_LABELS)
    response = tools_client.post(
        "/api/agent-definitions/",
        json={"name": f"e2e-grouped-agent-{unique_suffix()}", "group": tool_label["id"]},
        expect=None,
    )
    assert_error(response, 400, "invalid")


# Filter presets


PRESETS = {
    "tools": ("/api/tool-filter-presets/", {"sortOrder": "name", "unusedOnly": True}),
    "flows": ("/api/flow-filter-presets/", {"sortOrder": "name"}),
}


@pytest.fixture(params=sorted(PRESETS))
def preset_api(request: pytest.FixtureRequest) -> tuple[str, dict]:
    return PRESETS[request.param]


def preset_body(base_filter: dict, label_ids: list[int] | None = None) -> dict:
    filter_body = {**base_filter, "includedLabelIds": label_ids or []}
    return {"name": f"e2e-preset-{unique_suffix()}", "filter_body": filter_body}


def test_preset_is_created_listed_updated_and_deleted(tools_client: ApiClient, preset_api: tuple[str, dict]) -> None:
    path, base_filter = preset_api
    label = create_label(tools_client, TOOL_LABELS if "tool" in path else FLOW_LABELS)
    body = preset_body(base_filter, [label["id"]])
    created = tools_client.post(path, json=body, expect=201).json()
    assert created["name"] == body["name"]
    assert created["filter_body"] == body["filter_body"]
    assert created["id"] in ids_in(tools_client, path)
    detail = f"{path}{created['id']}/"
    assert tools_client.get(detail).json()["filter_body"]["includedLabelIds"] == [label["id"]]
    renamed = tools_client.patch(detail, json={"name": f"renamed-{unique_suffix()}"}).json()
    assert renamed["filter_body"] == body["filter_body"]
    tools_client.delete(detail, expect=204)
    assert_error(tools_client.get(detail, expect=None), 404, "not_found")


def test_preset_name_is_unique_per_author(tools_client: ApiClient, preset_api: tuple[str, dict]) -> None:
    path, base_filter = preset_api
    body = preset_body(base_filter)
    tools_client.post(path, json=body, expect=201)
    envelope = assert_error(tools_client.post(path, json=body, expect=None), 400, "invalid")
    assert "name" in envelope["message"]


@pytest.mark.parametrize(
    "filter_body",
    [{"unknownKey": 1}, {"includedLabelIds": "not-a-list"}, ["not", "an", "object"]],
    ids=["unknown_key", "wrong_type", "not_an_object"],
)
def test_preset_body_shape_is_validated(
    tools_client: ApiClient, preset_api: tuple[str, dict], filter_body: object
) -> None:
    path, _ = preset_api
    response = tools_client.post(
        path, json={"name": f"e2e-preset-{unique_suffix()}", "filter_body": filter_body}, expect=None
    )
    envelope = assert_error(response, 400, "invalid")
    assert "filter_body" in envelope["message"]


def test_preset_is_private_to_its_author(
    tools_client: ApiClient, reader_client: ApiClient, preset_api: tuple[str, dict]
) -> None:
    path, base_filter = preset_api
    created = tools_client.post(path, json=preset_body(base_filter), expect=201).json()
    assert created["id"] not in ids_in(reader_client, path)
    assert_error(reader_client.get(f"{path}{created['id']}/", expect=None), 404, "not_found")
    assert_error(reader_client.delete(f"{path}{created['id']}/", expect=None), 404, "not_found")


# Organization isolation


@pytest.mark.parametrize("base", ALL_LABEL_PATHS, ids=["flow", "tool", "agent"])
def test_other_organization_does_not_see_the_label(
    tools_client: ApiClient, other_org_superadmin_client: ApiClient, base: str
) -> None:
    label = create_label(tools_client, base)
    path = label_path(base, label)
    assert_error(other_org_superadmin_client.get(path, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.patch(path, json={"name": "stolen"}, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.delete(path, expect=None), 404, "not_found")
    assert label["id"] not in ids_in(other_org_superadmin_client, base)
    # The label is still there, under its old name.
    assert tools_client.get(path).json()["name"] == label["name"]


@pytest.mark.parametrize("base", ALL_LABEL_PATHS, ids=["flow", "tool", "agent"])
def test_a_label_of_another_organization_cannot_be_a_parent(
    tools_client: ApiClient, other_org_superadmin_client: ApiClient, base: str
) -> None:
    foreign = create_label(other_org_superadmin_client, base)
    response = tools_client.post(base, json={"name": f"e2e-{unique_suffix()}", "parent": foreign["id"]}, expect=None)
    assert_error(response, 400, "invalid")


def test_other_organizations_preset_is_not_visible(
    tools_client: ApiClient, other_org_superadmin_client: ApiClient, preset_api: tuple[str, dict]
) -> None:
    path, base_filter = preset_api
    created = tools_client.post(path, json=preset_body(base_filter), expect=201).json()
    assert created["id"] not in ids_in(other_org_superadmin_client, path)
    assert_error(other_org_superadmin_client.get(f"{path}{created['id']}/", expect=None), 404, "not_found")
