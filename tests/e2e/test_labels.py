"""Labels and saved flow filter presets.

Four independent label trees share one table and are told apart by the endpoint that creates
them (src/django_app/tables/models/label_models.py). Every tree nests:
- `/api/labels/` flow labels, attached to flows as `label_ids`; `GET /api/graphs/?label_id=` filters
  by them, descendants included;
- `/api/tool-labels/` tool labels, attached to python tools and MCP tools as `labels`; the tool list
  filters by them on the server too, which `test_ui_labels.py` covers through the browser;
- `/api/agent-labels/` agent labels, attached to agents as `labels`;
- `/api/surface-labels/` surface labels, attached to shared surfaces as `labels` (a surface an
  agent owns carries none).
Deleting a label detaches it everywhere. A saved filter preset (`/api/flow-filter-presets/`) is a
name and a `filter_body` (which may list label ids), private to its author.
"""

import pytest

from helpers.api import ApiClient, assert_error, assert_field_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.mcp_tools import create_mcp_tool
from helpers.python_tools import create_python_tool, create_surface

FLOW_LABELS = "/api/labels/"
TOOL_LABELS = "/api/tool-labels/"
AGENT_LABELS = "/api/agent-labels/"
SURFACE_LABELS = "/api/surface-labels/"
ALL_LABEL_PATHS = [FLOW_LABELS, TOOL_LABELS, AGENT_LABELS, SURFACE_LABELS]
LABEL_TREE_IDS = ["flow", "tool", "agent", "surface"]
AGENTS = "/api/agent-definitions/"
SURFACES = "/api/surfaces/"
FLOW_PRESETS = "/api/flow-filter-presets/"
PRESET_FILTER = {"sortOrder": "name"}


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


def create_labelled_agent(client: ApiClient, label_ids: list[int]) -> dict:
    body = {"name": f"e2e-labelled-agent-{unique_suffix()}", "labels": label_ids}
    return client.post(AGENTS, json=body, expect=201).json()


# Creating, nesting, renaming


@pytest.mark.parametrize("base", ALL_LABEL_PATHS, ids=LABEL_TREE_IDS)
def test_label_is_created_and_nested_with_a_path(tools_client: ApiClient, base: str) -> None:
    parent = create_label(tools_client, base)
    child = create_label(tools_client, base, name="child", parent=parent["id"])
    assert parent["parent"] is None
    assert child["parent"] == parent["id"]
    assert child["full_path"] == f"{parent['name']}/child"
    listed = page_results(tools_client.get(base, params={"name": "child", "limit": 1000}).json())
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
    labels = {base: create_label(tools_client, base, name=name) for base in ALL_LABEL_PATHS}
    assert len({label["id"] for label in labels.values()}) == 4
    for base, label in labels.items():
        assert ids_in(tools_client, base, name=name) == {label["id"]}
    # A label of one tree is not found through another tree's endpoint.
    assert_error(tools_client.get(label_path(TOOL_LABELS, labels[FLOW_LABELS]), expect=None), 404, "not_found")
    assert_error(tools_client.get(label_path(SURFACE_LABELS, labels[AGENT_LABELS]), expect=None), 404, "not_found")


@pytest.mark.parametrize(
    ("base", "parent_base"),
    [(TOOL_LABELS, FLOW_LABELS), (AGENT_LABELS, SURFACE_LABELS), (SURFACE_LABELS, AGENT_LABELS)],
    ids=["tool_under_flow", "agent_under_surface", "surface_under_agent"],
)
def test_a_parent_must_come_from_the_same_tree(tools_client: ApiClient, base: str, parent_base: str) -> None:
    parent = create_label(tools_client, parent_base)
    body = {"name": f"e2e-{unique_suffix()}", "parent": parent["id"]}
    assert_field_error(tools_client.post(base, json=body, expect=None), 400, "parent", "invalid")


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
    # A label of another tree is refused like a missing one.
    assert_field_error(response, 400, "labels", "does_not_exist")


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


# Agent labels on agents, surface labels on shared surfaces


def test_labels_are_set_on_agents_and_shared_surfaces(tools_client: ApiClient) -> None:
    agent_label = create_label(tools_client, AGENT_LABELS)
    child_label = create_label(tools_client, AGENT_LABELS, parent=agent_label["id"])
    surface_label = create_label(tools_client, SURFACE_LABELS)
    agent = create_labelled_agent(tools_client, [agent_label["id"], child_label["id"]])
    assert set(agent["labels"]) == {agent_label["id"], child_label["id"]}
    surface = create_surface(tools_client, labels=[surface_label["id"]])
    assert surface["labels"] == [surface_label["id"]]
    # Renaming the labels keeps them attached.
    for base, label in ((AGENT_LABELS, agent_label), (SURFACE_LABELS, surface_label)):
        tools_client.patch(label_path(base, label), json={"name": f"renamed-{unique_suffix()}"})
    stored_agent = tools_client.get(f"{AGENTS}{agent['id']}/").json()
    assert set(stored_agent["labels"]) == {agent_label["id"], child_label["id"]}
    assert tools_client.get(f"{SURFACES}{surface['id']}/").json()["labels"] == [surface_label["id"]]


def test_deleting_agent_and_surface_labels_detaches_them(tools_client: ApiClient) -> None:
    parent = create_label(tools_client, AGENT_LABELS)
    child = create_label(tools_client, AGENT_LABELS, parent=parent["id"])
    kept = create_label(tools_client, AGENT_LABELS)
    surface_label = create_label(tools_client, SURFACE_LABELS)
    agent = create_labelled_agent(tools_client, [child["id"], kept["id"]])
    surface = create_surface(tools_client, labels=[surface_label["id"]])
    # The child label is deleted with its parent.
    tools_client.delete(label_path(AGENT_LABELS, parent), expect=204)
    tools_client.delete(label_path(SURFACE_LABELS, surface_label), expect=204)
    assert tools_client.get(f"{AGENTS}{agent['id']}/").json()["labels"] == [kept["id"]]
    assert tools_client.get(f"{SURFACES}{surface['id']}/").json()["labels"] == []


def test_an_agents_own_surface_cannot_be_labelled(tools_client: ApiClient, tool_agent: dict) -> None:
    label = create_label(tools_client, SURFACE_LABELS)
    response = tools_client.post(
        SURFACES,
        json={"name": f"e2e-owned-{unique_suffix()}", "owner_agent": tool_agent["id"], "labels": [label["id"]]},
        expect=None,
    )
    assert_field_error(response, 400, "labels", "surface_invalid")


@pytest.mark.parametrize(
    ("item_path", "label_base"),
    [(AGENTS, TOOL_LABELS), (AGENTS, SURFACE_LABELS), (SURFACES, AGENT_LABELS)],
    ids=["tool_label_on_agent", "surface_label_on_agent", "agent_label_on_surface"],
)
def test_a_label_of_another_tree_is_refused_on_agents_and_surfaces(
    tools_client: ApiClient, item_path: str, label_base: str
) -> None:
    label = create_label(tools_client, label_base)
    body = {"name": f"e2e-mislabelled-{unique_suffix()}", "labels": [label["id"]]}
    assert_field_error(tools_client.post(item_path, json=body, expect=None), 400, "labels", "does_not_exist")


# Flow filter presets


def preset_body(label_ids: list[int] | None = None) -> dict:
    filter_body = {**PRESET_FILTER, "includedLabelIds": label_ids or []}
    return {"name": f"e2e-preset-{unique_suffix()}", "filter_body": filter_body}


def test_preset_is_created_listed_updated_and_deleted(tools_client: ApiClient) -> None:
    label = create_label(tools_client, FLOW_LABELS)
    body = preset_body([label["id"]])
    created = tools_client.post(FLOW_PRESETS, json=body, expect=201).json()
    assert created["name"] == body["name"]
    assert created["filter_body"] == body["filter_body"]
    assert created["id"] in ids_in(tools_client, FLOW_PRESETS)
    detail = f"{FLOW_PRESETS}{created['id']}/"
    assert tools_client.get(detail).json()["filter_body"]["includedLabelIds"] == [label["id"]]
    renamed = tools_client.patch(detail, json={"name": f"renamed-{unique_suffix()}"}).json()
    assert renamed["filter_body"] == body["filter_body"]
    tools_client.delete(detail, expect=204)
    assert_error(tools_client.get(detail, expect=None), 404, "not_found")


def test_preset_name_is_unique_per_author(tools_client: ApiClient) -> None:
    body = preset_body()
    tools_client.post(FLOW_PRESETS, json=body, expect=201)
    assert_field_error(tools_client.post(FLOW_PRESETS, json=body, expect=None), 400, "name", "invalid")


@pytest.mark.parametrize(
    "filter_body",
    [{"unknownKey": 1}, {"includedLabelIds": "not-a-list"}, ["not", "an", "object"]],
    ids=["unknown_key", "wrong_type", "not_an_object"],
)
def test_preset_body_shape_is_validated(tools_client: ApiClient, filter_body: object) -> None:
    response = tools_client.post(
        FLOW_PRESETS, json={"name": f"e2e-preset-{unique_suffix()}", "filter_body": filter_body}, expect=None
    )
    assert_field_error(response, 400, "filter_body", "invalid")


def test_preset_is_private_to_its_author(tools_client: ApiClient, reader_client: ApiClient) -> None:
    created = tools_client.post(FLOW_PRESETS, json=preset_body(), expect=201).json()
    detail = f"{FLOW_PRESETS}{created['id']}/"
    assert created["id"] not in ids_in(reader_client, FLOW_PRESETS)
    assert_error(reader_client.get(detail, expect=None), 404, "not_found")
    assert_error(reader_client.delete(detail, expect=None), 404, "not_found")


# Organization isolation


@pytest.mark.parametrize("base", ALL_LABEL_PATHS, ids=LABEL_TREE_IDS)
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


@pytest.mark.parametrize("base", ALL_LABEL_PATHS, ids=LABEL_TREE_IDS)
def test_a_label_of_another_organization_cannot_be_a_parent(
    tools_client: ApiClient, other_org_superadmin_client: ApiClient, base: str
) -> None:
    foreign = create_label(other_org_superadmin_client, base)
    response = tools_client.post(base, json={"name": f"e2e-{unique_suffix()}", "parent": foreign["id"]}, expect=None)
    assert_field_error(response, 400, "parent", "does_not_exist")


def test_other_organizations_preset_is_not_visible(
    tools_client: ApiClient, other_org_superadmin_client: ApiClient
) -> None:
    created = tools_client.post(FLOW_PRESETS, json=preset_body(), expect=201).json()
    assert created["id"] not in ids_in(other_org_superadmin_client, FLOW_PRESETS)
    assert_error(other_org_superadmin_client.get(f"{FLOW_PRESETS}{created['id']}/", expect=None), 404, "not_found")
