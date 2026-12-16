"""GET /api/graphs/{id}/storage-access-summary/: what the flow editor cannot know itself.

Per row of the flow's Flow files: the actions the caller may tick, untick or pick on it
(`entity_actions_allowed`; a folder: on the folder and everything inside it). Per node with
file access: whether it is locked for the caller and, for an agent or task node, what its
surfaces ask and what the flow gives. A file the caller cannot view is named only, and a
surface the caller may not see adds nothing.
"""

from types import SimpleNamespace

import pytest
from agents.models import AgentDefinition, Surface, SurfaceStorageItem
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework import status

from rbac.models.enums import Permission
from tables.models import Graph, PythonCode
from tables.models.graph_models import AgentNode, PythonNode
from tests.api_tests.test_flow_files_save import _row as _flow_files_row
from tests.api_tests.test_flow_files_save import _saver_client, reports  # noqa: F401  -- fixture
from tests.api_tests.test_machine_file_access_ceiling import (  # noqa: F401  -- fixtures
    ALLOW,
    DENY,
    editor_client,
    editor_role,
    finance,
    flow,
    viewer,
    viewer_client,
    viewer_role,
)
from tests.api_tests.test_node_file_access_lock import _locked_python_node
from tests.entity_permission_fixtures import give_rule, store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

LIST, READ, CREATE, UPDATE, DELETE = (
    Permission.LIST,
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
)
EVERY_FILE_ACTION = READ | CREATE | UPDATE | DELETE
EVERY_ROW_ACTION = LIST | READ | UPDATE | DELETE
MISSING_ID = 999_999


def _python_node_picking(flow, row, name):
    node = PythonNode.objects.create(
        graph=flow, node_name=name, python_code=PythonCode.objects.create(code="def main(): return 1")
    )
    node.graph_storage_file_permissions.add(row)
    return node


def _agent_node_listing(flow, surface):
    node = AgentNode.objects.create(graph=flow, node_name="analyst")
    node.surface_list.set([surface])
    return node


@pytest.fixture
def hr(acme, viewer_role):
    """The folder "hr/" holding "salaries.csv", which the viewer's own rule hides, and the
    surface HR (no owner agent, so the viewer sees it) asking View on "hr/"."""
    folder, salaries = store(acme, "hr/", "hr/salaries.csv")
    give_rule(viewer_role, salaries, 0)
    surface = Surface.objects.create(org=acme, name="HR")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=folder, can_view=ALLOW)
    return SimpleNamespace(folder=folder, salaries=salaries, surface=surface)


def _summary(client, flow):
    response = client.get(f"/api/graphs/{flow.pk}/storage-access-summary/")
    assert response.status_code == status.HTTP_200_OK, response.content
    return response


def _row_of(body, storage_file):
    (row,) = [row for row in body["storage_file_permissions"] if row["storage_file"] == storage_file.pk]
    return row


def _node_of(body, node_type, node):
    (entry,) = [entry for entry in body["nodes"] if (entry["node_type"], entry["id"]) == (node_type, node.pk)]
    return entry


def _requests(node_entry):
    """`{storage file id: (requested actions, given actions)}` of a node's surface file requests."""
    return {
        request["storage_file"]: (set(request["requested_actions"]), set(request["given_actions"]))
        for request in node_entry["surface_file_requests"]
    }


def _integers(value):
    """Every integer anywhere in a JSON body."""
    if isinstance(value, dict):
        return [number for item in value.values() for number in _integers(item)]
    if isinstance(value, list):
        return [number for item in value for number in _integers(item)]
    return [value] if isinstance(value, int) and not isinstance(value, bool) else []


# ---- rows: the caller's actions -------------------------------------------------------


@pytest.mark.django_db
def test_a_row_the_caller_holds_partly_lists_exactly_the_held_actions(django_user_model, acme, flow):
    client, _ = _saver_client(django_user_model, acme, READ | DELETE)
    (report,) = store(acme, "report.csv")
    _flow_files_row(flow, report, EVERY_ROW_ACTION)

    row = _row_of(_summary(client, flow).json(), report)

    assert set(row["entity_actions_allowed"]) == {"list", "read", "delete"}
    assert row["reference_names"] == {"storage_file": "report.csv"}


@pytest.mark.django_db
def test_a_folder_row_with_a_file_inside_the_caller_cannot_edit_has_no_edit(
    django_user_model, acme, flow, reports
):
    client, role = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    (inside,) = store(acme, "reports/salaries-q1.csv")
    give_rule(role, inside, READ | DELETE)
    _flow_files_row(flow, reports, EVERY_ROW_ACTION)

    row = _row_of(_summary(client, flow).json(), reports)

    assert set(row["entity_actions_allowed"]) == {"list", "read", "delete"}


@pytest.mark.django_db
def test_a_row_whose_file_the_caller_cannot_view_is_named_only(django_user_model, acme, flow):
    client, role = _saver_client(django_user_model, acme, EVERY_FILE_ACTION)
    (hidden,) = store(acme, "salaries.csv")
    give_rule(role, hidden, 0)
    _flow_files_row(flow, hidden, LIST | READ)

    response = _summary(client, flow)

    (row,) = response.json()["storage_file_permissions"]
    (row_in_flow_detail,) = client.get(f"/api/graphs/{flow.pk}/").json()["storage_file_permissions"]
    assert row["storage_file"] is None
    assert row["reference_names"] == row_in_flow_detail["reference_names"]
    assert set(row["actions"]) == {"list", "read"}
    assert row["entity_actions_allowed"] == []
    assert response.content.decode().count("salaries.csv") == 1
    assert hidden.pk not in _integers(response.json())


@pytest.mark.django_db
def test_a_hidden_row_lists_only_the_nodes_that_picked_it(viewer_client, flow, hr):
    # The agent's surface asks on "hr/", which covers the hidden file's path: listing the
    # agent under the hidden row would tell the caller where that file sits.
    code = _python_node_picking(flow, _flow_files_row(flow, hr.salaries, READ), "code")
    _agent_node_listing(flow, hr.surface)

    (row,) = _summary(viewer_client, flow).json()["storage_file_permissions"]

    assert row["storage_file"] is None
    assert row["used_by"] == [{"node_type": "python_node", "id": code.pk, "node_name": "code"}]


@pytest.mark.django_db
def test_a_hidden_row_does_not_change_what_an_agent_is_shown_as_given(viewer_client, acme, flow, hr):
    # The flow's only row under "hr/" is the hidden "hr/salaries.csv"; the control flow has
    # no row under "hr/". Both must read the same, or the caller learns a hidden file is there.
    _flow_files_row(flow, hr.salaries, READ)
    agent = _agent_node_listing(flow, hr.surface)
    control_flow = Graph.objects.create(name="control", org=acme)
    control_agent = _agent_node_listing(control_flow, hr.surface)

    shown = _requests(_node_of(_summary(viewer_client, flow).json(), "agent_node", agent))
    control = _requests(
        _node_of(_summary(viewer_client, control_flow).json(), "agent_node", control_agent)
    )

    assert shown[hr.folder.pk] == control[hr.folder.pk] == ({"read"}, set())


# ---- nodes: the lock, and what agents ask and get -------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("caller", "locked"),
    [
        pytest.param("viewer_client", True, id="caller-without-edit-on-the-picked-row"),
        pytest.param("editor_client", False, id="caller-holding-the-picked-row"),
    ],
)
def test_a_node_reads_as_locked_only_for_a_caller_lacking_its_file_access(
    request, flow, reports, finance, caller, locked
):
    node = _locked_python_node(flow, reports, finance).node

    body = _summary(request.getfixturevalue(caller), flow).json()

    assert _node_of(body, "python_node", node)["is_file_access_locked"] is locked
    assert {"node_type": "python_node", "id": node.pk, "node_name": "code"} in _row_of(body, reports)[
        "used_by"
    ]


@pytest.mark.django_db
def test_an_agent_asking_more_than_the_flow_gives_reads_the_requested_and_the_given_actions(
    viewer_client, acme, flow, finance
):
    # The surface Finance asks View + Edit on "finance/", which the flow gives View, and
    # View on "archive/", which the flow has no row for.
    (archive,) = store(acme, "archive/")
    SurfaceStorageItem.objects.create(surface=finance.surface, storage_file=archive, can_view=ALLOW)
    _flow_files_row(flow, finance.folder, READ)
    node = AgentNode.objects.create(graph=flow, node_name="analyst")
    node.surface_list.set([finance.surface])

    body = _summary(viewer_client, flow).json()

    node_entry = _node_of(body, "agent_node", node)
    assert _requests(node_entry) == {
        finance.folder.pk: ({"read", "update"}, {"read"}),
        archive.pk: ({"read"}, set()),
    }
    assert all(
        set(request["given_actions"]) <= set(request["requested_actions"])
        for request in node_entry["surface_file_requests"]
    )
    (finance_request,) = [
        request for request in node_entry["surface_file_requests"] if request["storage_file"] == finance.folder.pk
    ]
    assert finance_request["reference_names"] == {"storage_file": "finance/"}
    assert {"node_type": "agent_node", "id": node.pk, "node_name": "analyst"} in _row_of(
        body, finance.folder
    )["used_by"]


@pytest.mark.django_db
def test_a_surface_the_caller_may_not_see_adds_nothing_to_what_an_agent_asks(
    viewer_client, acme, flow, finance
):
    # The caller's role views no agent, so the surface owned by the agent "Clerk" is hidden
    # from them. Shown, it would add Delete on "finance/salaries.csv", which Finance does not
    # ask, and View on "clerk/notes.txt", which Finance does not cover and the caller may view.
    (notes,) = store(acme, "clerk/notes.txt")
    clerk = AgentDefinition.objects.create(org=acme, name="Clerk")
    owned = Surface.objects.create(org=acme, name="Clerk files", owner_agent=clerk)
    SurfaceStorageItem.objects.create(
        surface=owned, storage_file=finance.salaries, can_view=ALLOW, can_delete=ALLOW
    )
    SurfaceStorageItem.objects.create(surface=owned, storage_file=notes, can_view=ALLOW)
    _flow_files_row(flow, finance.folder, READ)
    node = AgentNode.objects.create(graph=flow, node_name="analyst")
    node.surface_list.set([finance.surface, owned])

    response = _summary(viewer_client, flow)

    requests = _node_of(response.json(), "agent_node", node)["surface_file_requests"]
    assert not [
        request
        for request in requests
        if "delete" in request["requested_actions"] or "delete" in request["given_actions"]
    ]
    assert notes.pk not in [request["storage_file"] for request in requests]
    assert "notes.txt" not in response.content.decode()
    assert "salaries.csv" not in response.content.decode()
    assert "Clerk files" not in response.content.decode()
    assert all(set(request["given_actions"]) <= set(request["requested_actions"]) for request in requests)
    assert _requests({"surface_file_requests": requests}) == {
        finance.folder.pk: ({"read", "update"}, {"read"})
    }


@pytest.mark.django_db
def test_a_surface_row_that_only_denies_adds_no_request_of_its_own(viewer_client, acme, flow, finance):
    # Design 3.3: Finance allows View + Edit on "finance/" and denies View on "finance/hr/";
    # the flow gives "finance/2026/" View.
    hr_folder, year_folder = store(acme, "finance/hr/", "finance/2026/")
    SurfaceStorageItem.objects.create(surface=finance.surface, storage_file=hr_folder, can_view=DENY)
    _flow_files_row(flow, year_folder, READ)
    node = _agent_node_listing(flow, finance.surface)

    body = _summary(viewer_client, flow).json()

    (request,) = _node_of(body, "agent_node", node)["surface_file_requests"]
    assert request["reference_names"] == {"storage_file": "finance/"}
    assert set(request["requested_actions"]) == {"read", "update"}
    assert set(request["given_actions"]) == {"read"}


@pytest.mark.django_db
def test_a_caller_without_surfaces_view_sees_no_surface_requests_and_no_agent_users(
    django_user_model, acme, flow, reports, finance
):
    client, _ = _saver_client(django_user_model, acme, READ)  # flows and file View, no surfaces
    code = _python_node_picking(flow, _flow_files_row(flow, reports, READ), "code")
    _flow_files_row(flow, finance.folder, READ)
    _agent_node_listing(flow, finance.surface)

    body = _summary(client, flow).json()

    assert [entry for entry in body["nodes"] if entry.get("surface_file_requests")] == []
    assert {user["node_type"] for row in body["storage_file_permissions"] for user in row["used_by"]} == {
        "python_node"
    }
    assert {"node_type": "python_node", "id": code.pk, "node_name": "code"} in _row_of(body, reports)["used_by"]


# ---- access and cost ------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("flow_of", ["hidden", "other organization"])
def test_a_hidden_or_foreign_flow_answers_like_a_missing_one(
    viewer_client, viewer_role, acme, beta, flow_of
):
    if flow_of == "hidden":
        refused_flow = Graph.objects.create(name="Payroll", org=acme)
        give_rule(viewer_role, refused_flow, 0)
    else:
        refused_flow = Graph.objects.create(name="Payroll", org=beta)

    refused = viewer_client.get(f"/api/graphs/{refused_flow.pk}/storage-access-summary/")
    missing = viewer_client.get(f"/api/graphs/{MISSING_ID}/storage-access-summary/")

    assert refused.status_code == missing.status_code == status.HTTP_404_NOT_FOUND
    assert refused.json() == missing.json()


def _queries_of_the_summary(client, acme, node_count):
    """Half code nodes, each picking its own folder row; half agent nodes listing a surface."""
    flow = Graph.objects.create(name=f"summary-{node_count}", org=acme)
    folders = store(acme, *(f"summary-{node_count}-{index}/" for index in range(node_count)))
    surface = Surface.objects.create(org=acme, name=f"Summary {node_count}")
    for index, folder in enumerate(folders):
        row = _flow_files_row(flow, folder, READ | UPDATE)
        if index % 2:
            _python_node_picking(flow, row, f"code-{index}")
        else:
            SurfaceStorageItem.objects.create(
                surface=surface, storage_file=folder, can_view=ALLOW, can_edit=ALLOW
            )
            AgentNode.objects.create(graph=flow, node_name=f"agent-{index}").surface_list.set([surface])
    with CaptureQueriesContext(connection) as queries:
        response = _summary(client, flow)
    assert len(response.json()["nodes"]) == node_count
    assert len(response.json()["storage_file_permissions"]) == node_count
    return len(queries)


@pytest.mark.django_db
def test_the_query_count_does_not_grow_with_the_nodes_and_rows(editor_client, acme):
    assert _queries_of_the_summary(editor_client, acme, 20) == _queries_of_the_summary(
        editor_client, acme, 2
    )
