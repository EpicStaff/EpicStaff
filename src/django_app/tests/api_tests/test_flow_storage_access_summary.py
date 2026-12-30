"""What the flow editor cannot know itself about a flow's file access.

GET /api/graphs/{id}/storage-access-summary/: per row of the flow's Flow files, the actions
the caller may tick, untick or pick on it (`entity_actions_allowed`; a folder: on the folder
and everything inside it). Per node with file access: whether it is locked for the caller
and, for an agent or task node, what its surfaces ask and what it gets, resolved over all
rows; a request whose result rows or surfaces the caller cannot see change is marked
`affected_by_hidden`. `access_notes`: what storage cannot express on paths the caller can
view.

POST /api/graphs/{id}/storage-access-preview/: what unsaved Flow files rows would change
per node (`gained`, `lost`); a change only hidden rows or surfaces make is told as
`has_hidden_changes`, never named.

A file the caller cannot view is named only in its own row, and a surface the caller may
not see adds nothing.
"""

from types import SimpleNamespace

import pytest
from agents.models import AgentDefinition, Surface, SurfaceStorageItem
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework import status

from rbac.models import OrganizationUser, RolePermission
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, PythonCode
from tables.models.graph_models import AgentNode, PythonNode
from tables.services.machine_file_access.flow_files import flow_file_actions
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
from tests.entity_permission_fixtures import client_of, give_rule, make_role, store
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


def _preview(client, flow, *rows):
    """POST the unsaved Flow files `(file, [actions])` per row to the preview."""
    return client.post(
        f"/api/graphs/{flow.pk}/storage-access-preview/",
        {
            "storage_file_permissions": [
                {"storage_file": storage_file.pk, "actions": actions} for storage_file, actions in rows
            ]
        },
        format="json",
    )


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


def _closed_by_a_hidden_subfolder_row(acme, viewer_role, flow):
    # The surface asks View on "finance/private/q1.csv", a file the caller may view; the
    # flow gives View on "finance/" and closes "finance/private/" by a row the caller
    # cannot see. Read by the rows the caller can view alone, q1.csv would be given.
    folder, private, q1 = store(acme, "finance/", "finance/private/", "finance/private/q1.csv")
    give_rule(viewer_role, private, 0)
    give_rule(viewer_role, q1, READ)
    surface = Surface.objects.create(org=acme, name="Quarter")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=q1, can_view=ALLOW)
    _flow_files_row(flow, folder, READ)
    _flow_files_row(flow, private, 0)
    return [surface], q1, private


def _a_hidden_deny_on_a_file_the_flow_already_closes(acme, viewer_role, flow):
    # The flow gives View on "finance/" and closes "finance/x.txt" by a row the caller can
    # view; a surface hidden from them (its owner agent they cannot view) also denies View
    # on x.txt. A deny where nothing is allowed anyway changes nothing the agent gets.
    folder, closed = store(acme, "finance/", "finance/x.txt")
    shown = Surface.objects.create(org=acme, name="Finance")
    SurfaceStorageItem.objects.create(surface=shown, storage_file=folder, can_view=ALLOW)
    hidden = Surface.objects.create(
        org=acme, name="Clerk files", owner_agent=AgentDefinition.objects.create(org=acme, name="Clerk")
    )
    SurfaceStorageItem.objects.create(surface=hidden, storage_file=closed, can_view=DENY)
    _flow_files_row(flow, folder, READ)
    _flow_files_row(flow, closed, 0)
    return [shown, hidden], folder, None


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("build", "given", "affected_by_hidden", "closed_inside"),
    [
        pytest.param(
            _closed_by_a_hidden_subfolder_row,
            set(),
            True,
            {},
            id="hidden-row-closes-the-asked-file",
        ),
        pytest.param(
            _a_hidden_deny_on_a_file_the_flow_already_closes,
            {"read"},
            False,
            # The viewable row closing x.txt is its own request; the hidden deny there
            # changes nothing the agent gets, so it does not affect it either.
            {"finance/x.txt": ({"read"}, set(), False)},
            id="hidden-deny-changes-nothing-allowed",
        ),
    ],
)
def test_a_hidden_flow_files_row_is_told_as_affecting_a_request_never_as_given(
    viewer_client, viewer_role, acme, flow, build, given, affected_by_hidden, closed_inside
):
    surfaces, asked, hidden = build(acme, viewer_role, flow)
    node = AgentNode.objects.create(graph=flow, node_name="analyst")
    node.surface_list.set(surfaces)

    response = _summary(viewer_client, flow)

    body = response.json()
    request, *inner = _node_of(body, "agent_node", node)["surface_file_requests"]
    assert request["storage_file"] == asked.pk
    assert set(request["requested_actions"]) == {"read"}
    assert set(request["given_actions"]) == given
    assert request["affected_by_hidden"] is affected_by_hidden
    assert {
        row["reference_names"]["storage_file"]: (
            set(row["requested_actions"]),
            set(row["given_actions"]),
            row["affected_by_hidden"],
        )
        for row in inner
    } == closed_inside
    if hidden is not None:
        # Named only by its own row of the Flow files, as the flow's detail names it.
        assert hidden.pk not in _integers(body)
        assert response.content.decode().count(f'"{hidden.name}"') == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("inner_actions", "hide_inner", "expected", "affected_by_hidden"),
    [
        pytest.param(
            0,
            False,
            {
                "storage/": ({"list", "read", "update", "delete"}, {"list", "read"}),
                # A file has no List.
                "storage/teams/developer/story2_plan.md": ({"read", "update", "delete"}, set()),
            },
            False,
            id="closed-inside-gets-its-own-request",
        ),
        pytest.param(
            READ | UPDATE | DELETE,
            False,
            {"storage/": ({"list", "read", "update", "delete"}, None)},
            False,
            id="given-in-full-inside-adds-no-request",
        ),
        pytest.param(
            0,
            True,
            {"storage/": ({"list", "read", "update", "delete"}, {"list", "read"})},
            True,
            id="closed-inside-by-a-row-the-caller-cannot-see-is-not-named",
        ),
    ],
)
def test_a_path_inside_an_asked_folder_the_flow_gives_less_on_is_its_own_request(
    viewer_client, viewer_role, acme, flow, inner_actions, hide_inner, expected, affected_by_hidden
):
    # The surface asks List, View, Edit and Delete on "storage/"; the flow gives "storage/"
    # List + View and has a row of its own on a file inside.
    folder, plan = store(acme, "storage/", "storage/teams/developer/story2_plan.md")
    if hide_inner:
        give_rule(viewer_role, plan, 0)
    surface = Surface.objects.create(org=acme, name="Everything")
    SurfaceStorageItem.objects.create(
        surface=surface,
        storage_file=folder,
        can_list=ALLOW,
        can_view=ALLOW,
        can_edit=ALLOW,
        can_delete=ALLOW,
    )
    _flow_files_row(flow, folder, LIST | READ)
    _flow_files_row(flow, plan, inner_actions)
    node = _agent_node_listing(flow, surface)

    response = _summary(viewer_client, flow)

    requests = _node_of(response.json(), "agent_node", node)["surface_file_requests"]
    by_path = {request["reference_names"]["storage_file"]: request for request in requests}
    assert set(by_path) == set(expected)
    for path, (requested, given) in expected.items():
        assert set(by_path[path]["requested_actions"]) == requested
        if given is not None:
            assert set(by_path[path]["given_actions"]) == given
    assert by_path["storage/"]["storage_file"] == folder.pk
    assert by_path["storage/"]["affected_by_hidden"] is affected_by_hidden
    if hide_inner:
        # Named only by its own row of the Flow files, as the flow's detail names it.
        assert plan.pk not in _integers(response.json())
        assert response.content.decode().count(f'"{plan.name}"') == 1


def _a_file_the_flow_closes_inside_a_folder_the_surfaces_close(acme, flow):
    # The surface asks View on "storage/", closes "storage/sub/" and reopens View on
    # "storage/sub/x.txt"; the flow gives View on "storage/" and closes x.txt. The node gets
    # nothing on "storage/sub/", so the flow's row on x.txt closes nothing it would get.
    folder, sub, x = store(acme, "storage/", "storage/sub/", "storage/sub/x.txt")
    surface = Surface.objects.create(org=acme, name="Everything")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=folder, can_view=ALLOW)
    SurfaceStorageItem.objects.create(surface=surface, storage_file=sub)
    SurfaceStorageItem.objects.create(surface=surface, storage_file=x, can_view=ALLOW)
    _flow_files_row(flow, folder, READ)
    _flow_files_row(flow, x, 0)
    return surface


def _a_file_the_flow_closes_inside_a_folder_reopened_inside_a_closed_one(acme, flow):
    # The flow gives View on "a/", closes "a/b/", reopens View on "a/b/c/" and closes
    # "a/b/c/d.txt"; the surface asks View on "a/". A folder reopened inside a closed one
    # gives nothing when enforced, so the row on d.txt closes nothing the node would get.
    a, b, c, d = store(acme, "a/", "a/b/", "a/b/c/", "a/b/c/d.txt")
    surface = Surface.objects.create(org=acme, name="Everything")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=a, can_view=ALLOW)
    _flow_files_row(flow, a, READ)
    _flow_files_row(flow, b, 0)
    _flow_files_row(flow, c, READ)
    _flow_files_row(flow, d, 0)
    return surface


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("build", "expected"),
    [
        pytest.param(
            _a_file_the_flow_closes_inside_a_folder_the_surfaces_close,
            {"storage/": ({"read"}, {"read"})},
            id="surfaces-close-the-folder-around-the-closed-file",
        ),
        pytest.param(
            _a_file_the_flow_closes_inside_a_folder_reopened_inside_a_closed_one,
            {"a/": ({"read"}, {"read"}), "a/b/": ({"read"}, set())},
            id="closed-inside-open-drops-the-folder-around-the-closed-file",
        ),
    ],
)
def test_a_path_inside_is_its_own_request_only_where_it_closes_what_the_node_would_get(
    viewer_client, acme, flow, build, expected
):
    node = _agent_node_listing(flow, build(acme, flow))

    requests = _node_of(_summary(viewer_client, flow).json(), "agent_node", node)["surface_file_requests"]

    assert {
        request["reference_names"]["storage_file"]: (
            set(request["requested_actions"]),
            set(request["given_actions"]),
        )
        for request in requests
    } == expected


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


# ---- access notes: what storage cannot express ---------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("subfolder_hidden", "agent_viewable", "surfaces_viewable"),
    [
        pytest.param(False, True, True, id="viewable"),
        pytest.param(True, True, True, id="hidden"),
        pytest.param(False, False, True, id="viewable-path-of-an-agent-the-caller-cannot-view"),
        pytest.param(False, True, False, id="caller-without-surfaces-view"),
    ],
)
def test_access_notes_tell_storage_limits_only_on_paths_the_caller_can_view(
    viewer_client, viewer_role, acme, flow, subfolder_hidden, agent_viewable, surfaces_viewable
):
    # The surface Docs gives List + View on "docs/"; the flow gives List + View on "docs/",
    # closes "docs/private/" and gives View on "docs/private/keep.txt". The agent's full
    # listing of "docs/" still shows the names inside "docs/private/", and keep.txt, open
    # inside a closed folder inside an open one, stays closed in storage. The agent's page
    # is linked only for a caller who may view the agent. Only Docs creates both notes, so
    # a caller who may not view surfaces gets neither: a note would tell what Docs allows.
    if not surfaces_viewable:
        RolePermission.objects.filter(role=viewer_role, resource_type=ResourceType.SURFACES.value).delete()
    if agent_viewable:
        RolePermission.objects.create(
            role=viewer_role,
            resource_type=ResourceType.AGENTS.value,
            permissions=int(READ),
            allowed_permissions=int(READ),
        )
    docs, private, keep = store(acme, "docs/", "docs/private/", "docs/private/keep.txt")
    if subfolder_hidden:
        give_rule(viewer_role, private, 0)
    surface = Surface.objects.create(org=acme, name="Docs")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=docs, can_list=ALLOW, can_view=ALLOW)
    _flow_files_row(flow, docs, LIST | READ)
    _flow_files_row(flow, private, 0)
    _flow_files_row(flow, keep, READ)
    agent = AgentDefinition.objects.create(org=acme, name="Librarian")
    node = AgentNode.objects.create(graph=flow, node_name="analyst", agent_definition=agent)
    node.surface_list.set([surface])

    notes = _summary(viewer_client, flow).json()["access_notes"]

    node_reference = {"node_type": "agent_node", "id": node.pk, "node_name": "analyst"}
    expected = [
        {
            **node_reference,
            "storage_file": keep.pk,
            "reference_names": {"storage_file": "docs/private/keep.txt"},
            "action": "read",
            "kind": "closed_inside_open",
            "agent_definition_id": agent.pk if agent_viewable else None,
        },
        {
            **node_reference,
            "storage_file": private.pk,
            "reference_names": {"storage_file": "docs/private/"},
            "action": "list",
            "kind": "names_visible_in_listing",
            "agent_definition_id": agent.pk if agent_viewable else None,
        },
    ]
    assert sorted(notes, key=lambda note: note["kind"]) == (
        expected if surfaces_viewable and not subfolder_hidden else []
    )


# ---- preview: what unsaved Flow files rows would change, per node --------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("folder_actions", "file_actions", "keeps_the_file_row", "change"),
    [
        pytest.param(READ, 0, False, "gained", id="removing-a-closing-row-opens-the-file"),
        pytest.param(0, READ, False, "lost", id="removing-an-opening-row-closes-the-file"),
        pytest.param(READ, 0, True, None, id="unchanged-rows-change-nothing"),
    ],
)
def test_the_preview_tells_per_node_what_a_removed_row_gives_or_takes(
    viewer_client, flow, finance, folder_actions, file_actions, keeps_the_file_row, change
):
    # Flow files: "finance/" and "finance/salaries.csv". The agent's surface Finance gives
    # View + Edit on "finance/"; the code node picks the "finance/" row. The unsaved list
    # drops the salaries.csv row: the file is decided by the folder row again.
    folder_row = _flow_files_row(flow, finance.folder, folder_actions)
    _flow_files_row(flow, finance.salaries, file_actions)
    agent = _agent_node_listing(flow, finance.surface)
    code = _python_node_picking(flow, folder_row, "code")
    sent = [(finance.folder, flow_file_actions(folder_actions))]
    if keeps_the_file_row:
        sent.append((finance.salaries, flow_file_actions(file_actions)))

    response = _preview(viewer_client, flow, *sent)

    assert response.status_code == status.HTTP_200_OK, response.content
    salaries_read = [
        {
            "storage_file": finance.salaries.pk,
            "reference_names": {"storage_file": "finance/salaries.csv"},
            "actions": ["read"],
        }
    ]
    expected_nodes = (
        []
        if change is None
        else [
            {
                "node_type": node_type,
                "id": node.pk,
                "node_name": node.node_name,
                "gained": salaries_read if change == "gained" else [],
                "lost": salaries_read if change == "lost" else [],
            }
            for node_type, node in (("agent_node", agent), ("python_node", code))
        ]
    )
    body = response.json()
    assert body["has_hidden_changes"] is False
    assert sorted(body["nodes"], key=lambda entry: entry["node_type"]) == expected_nodes


@pytest.mark.django_db
def test_a_change_only_a_hidden_surface_feels_is_told_without_names(viewer_client, acme, flow, finance):
    # The caller's role views no agent, so the surface of the agent "Clerk", which gives View
    # on "clerk/notes.txt", is hidden from them. The flow gives View on "clerk/" and closes
    # notes.txt; dropping that row opens notes.txt to the agent through Clerk's surface only.
    folder, notes = store(acme, "clerk/", "clerk/notes.txt")
    clerk = AgentDefinition.objects.create(org=acme, name="Clerk")
    owned = Surface.objects.create(org=acme, name="Clerk files", owner_agent=clerk)
    SurfaceStorageItem.objects.create(surface=owned, storage_file=notes, can_view=ALLOW)
    _flow_files_row(flow, folder, READ)
    _flow_files_row(flow, notes, 0)
    node = AgentNode.objects.create(graph=flow, node_name="analyst")
    node.surface_list.set([finance.surface, owned])

    response = _preview(viewer_client, flow, (folder, ["read"]))

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json() == {"nodes": [], "has_hidden_changes": True}


@pytest.mark.django_db
def test_a_hidden_surface_repeating_a_told_gain_is_no_hidden_change(viewer_client, acme, flow):
    # The shown surface Docs allows View on "docs/"; Clerk's surface, hidden from the caller,
    # allows View on "docs/a.txt", a file they may view. Adding View on "docs/" to the flow
    # opens a.txt along with the folder: the told gain on "docs/" already says so.
    docs, inside = store(acme, "docs/", "docs/a.txt")
    shown = Surface.objects.create(org=acme, name="Docs")
    SurfaceStorageItem.objects.create(surface=shown, storage_file=docs, can_view=ALLOW)
    hidden = Surface.objects.create(
        org=acme, name="Clerk files", owner_agent=AgentDefinition.objects.create(org=acme, name="Clerk")
    )
    SurfaceStorageItem.objects.create(surface=hidden, storage_file=inside, can_view=ALLOW)
    node = AgentNode.objects.create(graph=flow, node_name="analyst")
    node.surface_list.set([shown, hidden])

    response = _preview(viewer_client, flow, (docs, ["read"]))

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json() == {
        "nodes": [
            {
                "node_type": "agent_node",
                "id": node.pk,
                "node_name": "analyst",
                "gained": [
                    {"storage_file": docs.pk, "reference_names": {"storage_file": "docs/"}, "actions": ["read"]}
                ],
                "lost": [],
            }
        ],
        "has_hidden_changes": False,
    }


@pytest.mark.django_db
def test_a_gain_a_hidden_surface_moves_off_the_shown_folder_is_a_hidden_change(
    viewer_client, acme, flow
):
    # The shown surface Docs allows View on "docs/"; Clerk's surface, hidden from the
    # caller, denies View on "docs/" and allows it on "docs/a.txt", a file they may view.
    # Adding View on "docs/" to the flow opens a.txt only: the caller's own view of the
    # surfaces predicts a gain on "docs/" that does not happen.
    docs, inside = store(acme, "docs/", "docs/a.txt")
    shown = Surface.objects.create(org=acme, name="Docs")
    SurfaceStorageItem.objects.create(surface=shown, storage_file=docs, can_view=ALLOW)
    hidden = Surface.objects.create(
        org=acme, name="Clerk files", owner_agent=AgentDefinition.objects.create(org=acme, name="Clerk")
    )
    SurfaceStorageItem.objects.create(surface=hidden, storage_file=docs, can_view=DENY)
    SurfaceStorageItem.objects.create(surface=hidden, storage_file=inside, can_view=ALLOW)
    node = AgentNode.objects.create(graph=flow, node_name="analyst")
    node.surface_list.set([shown, hidden])

    response = _preview(viewer_client, flow, (docs, ["read"]))

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["has_hidden_changes"] is True
    assert "Clerk" not in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("flow_actions", "expected_status"),
    [
        pytest.param(LIST | READ, status.HTTP_403_FORBIDDEN, id="flow-reader"),
        pytest.param(LIST | READ | UPDATE, status.HTTP_200_OK, id="flow-editor"),
    ],
)
def test_only_a_caller_who_may_edit_the_flow_may_preview_unsaved_flow_files(
    django_user_model, acme, flow, finance, flow_actions, expected_status
):
    # A reader cannot save Flow files, and the preview's answer per sent row would let them
    # probe what surfaces hidden from them give. Dropping the closing row on
    # "finance/salaries.csv" opens it to the agent through Finance.
    role = make_role(
        acme,
        "Flow previewer",
        **{
            ResourceType.FLOWS.value: int(flow_actions),
            ResourceType.SURFACES.value: int(READ),
            ResourceType.FILES.value: int(READ),
        },
    )
    user = django_user_model.objects.create_user(email="previewer@example.com", password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    _flow_files_row(flow, finance.folder, READ)
    _flow_files_row(flow, finance.salaries, 0)
    _agent_node_listing(flow, finance.surface)

    response = _preview(client_of(user, acme), flow, (finance.folder, ["read"]))

    assert response.status_code == expected_status, response.content
    if expected_status == status.HTTP_403_FORBIDDEN:
        assert "has_hidden_changes" not in response.json()
        assert "salaries" not in response.content.decode()
    else:
        assert [entry["gained"] for entry in response.json()["nodes"]] == [
            [
                {
                    "storage_file": finance.salaries.pk,
                    "reference_names": {"storage_file": "finance/salaries.csv"},
                    "actions": ["read"],
                }
            ]
        ]


@pytest.mark.django_db
def test_the_preview_answers_a_file_the_caller_cannot_view_like_a_missing_one(viewer_client, flow, hr):
    _agent_node_listing(flow, hr.surface)

    refused = _preview(viewer_client, flow, (hr.salaries, ["read"]))
    missing = _preview(viewer_client, flow, (SimpleNamespace(pk=MISSING_ID), ["read"]))

    assert refused.status_code == missing.status_code
    assert refused.json().keys() == missing.json().keys()
    assert "salaries" not in refused.content.decode()


# ---- access and cost ------------------------------------------------------------------


def _summary_request(client, flow_id):
    return client.get(f"/api/graphs/{flow_id}/storage-access-summary/")


def _preview_request(client, flow_id):
    return client.post(
        f"/api/graphs/{flow_id}/storage-access-preview/",
        {"storage_file_permissions": []},
        format="json",
    )


@pytest.mark.django_db
@pytest.mark.parametrize("flow_of", ["hidden", "other organization"])
@pytest.mark.parametrize("send", [_summary_request, _preview_request], ids=["summary", "preview"])
def test_a_hidden_or_foreign_flow_answers_like_a_missing_one(
    viewer_client, viewer_role, acme, beta, flow_of, send
):
    if flow_of == "hidden":
        refused_flow = Graph.objects.create(name="Payroll", org=acme)
        give_rule(viewer_role, refused_flow, 0)
    else:
        refused_flow = Graph.objects.create(name="Payroll", org=beta)

    refused = send(viewer_client, refused_flow.pk)
    missing = send(viewer_client, MISSING_ID)

    assert refused.status_code == missing.status_code == status.HTTP_404_NOT_FOUND
    assert refused.json() == missing.json()


def _queries_of(client, acme, node_count, endpoint):
    """Half code nodes, each picking its own folder row; half agent nodes of an agent listing a surface.

    The preview is sent every row with Edit dropped, so every node loses something.
    """
    flow = Graph.objects.create(name=f"{endpoint}-{node_count}", org=acme)
    folders = store(acme, *(f"{endpoint}-{node_count}-{index}/" for index in range(node_count)))
    surface = Surface.objects.create(org=acme, name=f"{endpoint} {node_count}")
    agent = AgentDefinition.objects.create(org=acme, name=f"{endpoint} {node_count}")
    for index, folder in enumerate(folders):
        row = _flow_files_row(flow, folder, READ | UPDATE)
        if index % 2:
            _python_node_picking(flow, row, f"code-{index}")
        else:
            SurfaceStorageItem.objects.create(
                surface=surface, storage_file=folder, can_view=ALLOW, can_edit=ALLOW
            )
            AgentNode.objects.create(
                graph=flow, node_name=f"agent-{index}", agent_definition=agent
            ).surface_list.set([surface])
    with CaptureQueriesContext(connection) as queries:
        if endpoint == "summary":
            response = _summary(client, flow)
        else:
            response = _preview(client, flow, *((folder, ["read"]) for folder in folders))
    assert response.status_code == status.HTTP_200_OK, response.content
    assert len(response.json()["nodes"]) == node_count
    return len(queries)


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint", ["summary", "preview"])
def test_the_query_count_does_not_grow_with_the_nodes_and_rows(editor_client, acme, endpoint):
    assert _queries_of(editor_client, acme, 20, endpoint) == _queries_of(
        editor_client, acme, 2, endpoint
    )
