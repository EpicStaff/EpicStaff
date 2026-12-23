"""The delegation ceiling: nobody can hand a machine a file action they do not hold.

The custom role "Files viewer" may view every file; "Files editor" may view, create,
edit and delete them. A machine is a row of a flow's Flow files, a surface, or what a
task or agent node gets in its flow: its surfaces intersected with the flow's Flow files.
Exercised over HTTP with the real services.
"""

from types import SimpleNamespace

import pytest
from agents.models import AgentDefinition
from agents.models.agent_models import AgentDefaultSurface
from agents.models.surface_models import (
    InlineSurface,
    InlineSurfaceStorageItem,
    Surface,
    SurfaceStorageItem,
)
from django.urls import reverse
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.models import Graph, GraphStorageFilePermission, PythonCode, StorageFile
from tables.models.graph_models import AgentNode, PythonNode, TaskNode
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.restore_service import RestoreService
from tests.api_tests.test_flow_files_save import _refused_entities, _stored
from tests.api_tests.test_flow_files_save import _row as _flow_files_row
from tests.entity_permission_fixtures import client_of, give_rule, make_role, store
from tests.error_envelope import error_codes, error_context, error_text
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE, EXPORT, USE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.EXPORT,
    Permission.USE,
)
EVERY_ACTION = READ | CREATE | UPDATE | DELETE | EXPORT | USE
CODE = {"code": "def main(): return 1", "entrypoint": "main"}
ALLOW, DENY, UNSET = "allow", "deny", "unset"


def _role(org, name, files):
    return make_role(
        org,
        name,
        **{
            ResourceType.FLOWS.value: int(EVERY_ACTION),
            ResourceType.SURFACES.value: int(READ | CREATE | UPDATE | DELETE),
            ResourceType.FILES.value: int(files),
        },
    )


def _member(django_user_model, org, role, email):
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


@pytest.fixture
def viewer_role(acme):
    return _role(acme, "Files viewer", READ)


@pytest.fixture
def editor_role(acme):
    return _role(acme, "Files editor", READ | CREATE | UPDATE | DELETE)


@pytest.fixture
def viewer(django_user_model, acme, viewer_role):
    return _member(django_user_model, acme, viewer_role, "files-viewer@example.com")


@pytest.fixture
def viewer_client(viewer, acme):
    return client_of(viewer, acme)


@pytest.fixture
def editor_client(django_user_model, acme, editor_role):
    return client_of(
        _member(django_user_model, acme, editor_role, "files-editor@example.com"), acme
    )


@pytest.fixture
def admin_client(client_as, admin_acme, acme):
    return client_of(admin_acme, acme)


@pytest.fixture
def flow(acme):
    return Graph.objects.create(name="ceiling-flow", org=acme)


@pytest.fixture
def report(acme):
    return store(acme, "report.csv")[0]


@pytest.fixture
def folder_with_a_hidden_file(acme, editor_role):
    """The folder "finance/" holding a file the editor may see and one their own rule hides."""
    folder, _, secret = store(acme, "finance/", "finance/q1.csv", "finance/salaries.csv")
    give_rule(editor_role, secret, 0)
    return folder


def _row(storage_file, **flags):
    return {"storage_file": storage_file.pk, **flags}


def _code():
    return PythonCode.objects.create(**CODE)


def _bulk_save(client, flow, **lists):
    flow.refresh_from_db()
    return client.post(
        reverse("graphs-save-flow", args=[flow.pk]),
        {"save_version": flow.save_version, **lists},
        format="json",
    )


def _flow_files(*rows):
    """The flow's Flow files as the bulk save takes them: `(file, [actions])` per row."""
    return {
        "storage_file_permissions": [
            {"storage_file": storage_file.pk, "actions": actions} for storage_file, actions in rows
        ]
    }


# ---- Flow files rows: what a folder row needs --------------------------------------


@pytest.mark.django_db
def test_a_folder_row_of_two_actions_is_refused_when_an_item_inside_lacks_only_one(
    editor_client, editor_role, acme, flow
):
    # The item holds view, so only its missing edit may refuse the row: each action of the
    # row is checked on its own, not "some action held" for the whole row.
    folder, _, view_only = store(acme, "ledger/", "ledger/a.csv", "ledger/b.csv")
    give_rule(editor_role, view_only, READ)

    response = _bulk_save(editor_client, flow, **_flow_files((folder, ["read", "update"])))

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert error_context(body)["denied_entities"] == [
        {"entity_type": "file", "id": view_only.pk, "name": "b.csv", "action": "update"},
        {"entity_type": "file", "id": folder.pk, "name": "ledger", "action": "update"},
    ]
    assert error_context(body)["has_hidden_denied_entities"] is False
    assert _stored(flow) == {}


@pytest.mark.django_db
def test_giving_edit_on_a_folder_needs_create_on_the_folders_inside_it(
    django_user_model, acme, flow
):
    # Edit on a folder lets the flow put new files anywhere under it, "contracts/archive/"
    # included, where the saver may edit but not create.
    folder, archive = store(acme, "contracts/", "contracts/archive/")
    role = _role(acme, "Contracts editor", READ)
    give_rule(role, folder, READ | CREATE | UPDATE)
    give_rule(role, archive, READ | UPDATE)
    client = client_of(_member(django_user_model, acme, role, "contracts@example.com"), acme)

    response = _bulk_save(client, flow, **_flow_files((folder, ["update"])))

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "file", "id": archive.pk, "name": "archive", "action": "create"},
        {"entity_type": "file", "id": folder.pk, "name": "contracts", "action": "create"},
    ]
    assert _stored(flow) == {}


@pytest.mark.django_db
def test_files_of_another_org_under_the_same_folder_path_never_reach_the_refusal(
    django_user_model, acme, beta, flow
):
    # Files are out of reach by default and the folder's rule gives what lies inside it, so
    # a file of the other organization, were it counted, would lack every action and make
    # the refusal affect an item the keeper doesn't have access to.
    role = _role(acme, "Payroll keeper", 0)
    folder, viewable = store(acme, "payroll/", "payroll/b.csv")
    give_rule(role, folder, READ | CREATE | UPDATE | DELETE)
    give_rule(role, viewable, READ)
    store(beta, "payroll/", "payroll/a.csv", "payroll/c.csv")
    keeper = client_of(_member(django_user_model, acme, role, "payroll-keeper@example.com"), acme)

    response = _bulk_save(keeper, flow, **_flow_files((folder, ["update"])))

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert error_context(body)["denied_entities"] == [
        {"entity_type": "file", "id": viewable.pk, "name": "b.csv", "action": "update"},
        {"entity_type": "file", "id": folder.pk, "name": "payroll", "action": "update"},
    ]
    assert error_context(body)["has_hidden_denied_entities"] is False


@pytest.fixture
def hr_folder(acme, viewer_role):
    """The folder "hr/" the viewer may view, holding a file their own rule hides."""
    folder, _, salaries = store(acme, "hr/", "hr/handbook.pdf", "hr/salaries.xlsx")
    give_rule(viewer_role, salaries, 0)
    return folder


@pytest.mark.django_db
def test_an_unchanged_folder_view_row_is_not_checked_again(viewer_client, flow, hr_folder):
    _flow_files_row(flow, hr_folder, READ)

    response = _bulk_save(viewer_client, flow, **_flow_files((hr_folder, ["read"])))

    assert response.status_code == status.HTTP_200_OK, response.content


# ---- agent and task nodes: judged on what they get in their flow ----------------------


@pytest.fixture
def finance(acme):
    """The folder "finance/" holding "salaries.csv", and the surface Finance: View + Edit on it."""
    folder, salaries = store(acme, "finance/", "finance/salaries.csv")
    surface = Surface.objects.create(org=acme, name="Finance")
    SurfaceStorageItem.objects.create(
        surface=surface, storage_file=folder, can_view=ALLOW, can_edit=ALLOW
    )
    return SimpleNamespace(folder=folder, salaries=salaries, surface=surface)


@pytest.mark.django_db
def test_attaching_a_surface_that_gives_nothing_in_the_flow_needs_nothing(
    viewer_client, viewer_role, acme, flow, finance
):
    give_rule(viewer_role, finance.folder, 0)
    _flow_files_row(flow, store(acme, "bob_data/")[0], READ)
    node = AgentNode.objects.create(graph=flow, node_name="analyst")

    response = viewer_client.patch(
        f"/api/agentnodes/{node.pk}/", {"surface_list": [finance.surface.pk]}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert list(node.surface_list.all()) == [finance.surface]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("node_model", "route"),
    [
        pytest.param(AgentNode, "/api/agentnodes/", id="agent-node"),
        pytest.param(TaskNode, "/api/tasknodes/", id="task-node"),
    ],
)
@pytest.mark.parametrize(
    ("lacks_view", "allowed"),
    [
        pytest.param(True, False, id="saver-without-view"),
        pytest.param(False, True, id="saver-with-view-without-edit"),
    ],
)
def test_attaching_a_surface_needs_what_it_gives_the_node_in_the_flow(
    viewer_client, viewer_role, flow, finance, node_model, route, lacks_view, allowed
):
    # The flow gives "finance/" View only, so the node gets View of the surface's
    # View + Edit. A file inside "finance/" the saver cannot view means they lack View on
    # the folder, which they still see and the refusal names.
    if lacks_view:
        give_rule(viewer_role, finance.salaries, 0)
    _flow_files_row(flow, finance.folder, READ)
    node = node_model.objects.create(graph=flow, node_name="analyst")

    response = viewer_client.patch(
        f"{route}{node.pk}/", {"surface_list": [finance.surface.pk]}, format="json"
    )

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert list(node.surface_list.all()) == [finance.surface]
    else:
        assert _refused_entities(response) == {("file", finance.folder.pk, "finance")}
        assert not node.surface_list.exists()


@pytest.mark.django_db
def test_inline_surface_rows_are_checked_in_bulk_save(viewer_client, flow, report):
    _flow_files_row(flow, report, READ | UPDATE)

    response = _bulk_save(
        viewer_client,
        flow,
        task_node_list=[
            {
                "graph": flow.pk,
                "node_name": "summarize",
                "inline_surface": {"storage_items": [_row(report, can_edit=ALLOW)]},
            }
        ],
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["denied_entities"][0]["id"] == report.pk
    assert not TaskNode.objects.filter(graph=flow).exists()


@pytest.mark.django_db
def test_removing_a_deny_row_under_a_shared_allow_needs_the_action_it_frees(
    acme, viewer_client, flow
):
    reports, final = store(acme, "reports/", "reports/final/")
    _flow_files_row(flow, reports, UPDATE)
    surface = Surface.objects.create(org=acme, name="Reports editing")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=reports, can_edit=ALLOW)
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([surface])
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=node),
        storage_file=final,
        can_edit=DENY,
    )

    response = viewer_client.patch(
        f"/api/tasknodes/{node.pk}/", {"inline_surface": {"storage_items": []}}, format="json"
    )

    _refused_entities(response)  # 403 entity_permission_denied
    assert InlineSurfaceStorageItem.objects.filter(storage_file=final, can_edit=DENY).exists()


@pytest.mark.django_db
def test_resaving_a_node_with_an_unchanged_surface_passes(
    editor_client, flow, folder_with_a_hidden_file, folder_surface
):
    _flow_files_row(flow, folder_with_a_hidden_file, READ | UPDATE)
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([folder_surface])

    response = _bulk_save(
        editor_client,
        flow,
        task_node_list=[
            {
                "id": node.pk,
                "graph": flow.pk,
                "node_name": "summarize",
                "surface_list": [folder_surface.pk],
                "inline_surface": None,
            }
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content


# ---- surfaces -----------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("inside", "saved"),
    [("reports/", False), ("reports/hr/", True)],
    ids=["inside-the-open-folder", "inside-the-closed-folder"],
)
def test_a_surface_list_is_measured_by_what_it_resolves_to(
    admin_client, acme, settings, inside, saved
):
    """Sixty files whose rows give nothing: each closed inside an open folder costs a place
    in the credential; inside a folder already closed they cost nothing."""
    settings.STORAGE_BUCKET_NAME = "epicstaff"
    settings.STORAGE_TEMPORARY_POLICY_MAX_BYTES = 4096
    reports, closed = store(acme, "reports/", "reports/hr/")
    invoices = store(acme, *(f"{inside}invoice-{index:04}-signed-copy.pdf" for index in range(60)))
    surface = Surface.objects.create(org=acme, name="Reports")

    response = admin_client.patch(
        reverse("surface-detail", args=[surface.pk]),
        {
            "storage_items": [
                _row(reports, can_view=ALLOW),
                _row(closed, can_view=DENY),
                *(_row(invoice) for invoice in invoices),
            ]
        },
        format="json",
    )

    if saved:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert SurfaceStorageItem.objects.filter(surface=surface).count() == 62
    else:
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert error_codes(response.json()) == ["temporary_policy_too_large"]
        assert not SurfaceStorageItem.objects.filter(surface=surface).exists()


@pytest.mark.django_db
def test_surface_row_widened_from_view_to_delete_is_checked(viewer_client, acme, report):
    surface = Surface.objects.create(org=acme, name="Reports")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=report, can_view=ALLOW)

    response = viewer_client.patch(
        reverse("surface-detail", args=[surface.pk]),
        {"storage_items": [_row(report, can_view=ALLOW, can_delete=ALLOW)]},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "file", "id": report.pk, "name": "report.csv", "action": "delete"}
    ]
    assert SurfaceStorageItem.objects.get(surface=surface).can_delete == UNSET


@pytest.mark.django_db
@pytest.mark.parametrize("list_of", ["surface", "flow files"])
def test_a_row_on_a_path_that_normalizes_to_another_one_is_refused_at_save(
    admin_client, acme, flow, list_of
):
    # Indexed before keys were checked: a credential would resolve it to "hr/", which no
    # ceiling judged.
    odd = StorageFile.objects.create(
        org=acme, path="mine/../hr/", name="hr", item_type="folder", parent_path="mine/../"
    )

    if list_of == "surface":
        surface = Surface.objects.create(org=acme, name="Mine")
        response = admin_client.patch(
            reverse("surface-detail", args=[surface.pk]),
            {"storage_items": [_row(odd, can_view=ALLOW)]},
            format="json",
        )
        list_field = "storage_items"
        stored = SurfaceStorageItem.objects.filter(storage_file=odd)
    else:
        response = _bulk_save(admin_client, flow, **_flow_files((odd, ["read"])))
        list_field = "storage_file_permissions"
        stored = GraphStorageFilePermission.objects.filter(storage_file=odd)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert error_text(response.json()) == (
        f'{list_field}.0.storage_file: Invalid pk "{odd.pk}" - object does not exist.'
    )
    assert not stored.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("list_of", ["surface", "flow files"])
def test_ticking_an_action_on_a_file_needs_it_even_where_the_folder_above_allows_it(
    viewer_client, acme, flow, list_of
):
    # The file's own row decides it: "q1.csv" is closed to Edit although "reports/"
    # allows Edit, so ticking Edit on it opens it, and the saver holds only View.
    folder, q1 = store(acme, "reports/", "reports/q1.csv")
    if list_of == "surface":
        surface = Surface.objects.create(org=acme, name="Reports")
        SurfaceStorageItem.objects.create(
            surface=surface, storage_file=folder, can_view=ALLOW, can_edit=ALLOW
        )
        SurfaceStorageItem.objects.create(surface=surface, storage_file=q1, can_view=ALLOW)
        response = viewer_client.patch(
            reverse("surface-detail", args=[surface.pk]),
            {
                "storage_items": [
                    _row(folder, can_view=ALLOW, can_edit=ALLOW),
                    _row(q1, can_view=ALLOW, can_edit=ALLOW),
                ]
            },
            format="json",
        )
        edit_is_stored = lambda: (  # noqa: E731
            SurfaceStorageItem.objects.get(surface=surface, storage_file=q1).can_edit == ALLOW
        )
    else:
        _flow_files_row(flow, folder, READ | UPDATE)
        _flow_files_row(flow, q1, READ)
        response = _bulk_save(
            viewer_client,
            flow,
            **_flow_files((folder, ["read", "update"]), (q1, ["read", "update"])),
        )
        edit_is_stored = lambda: bool(_stored(flow)[q1.pk] & UPDATE)  # noqa: E731

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "file", "id": q1.pk, "name": "q1.csv", "action": "update"}
    ]
    assert not edit_is_stored()


@pytest.fixture
def surface_denying_inside_a_shared_allow(acme, flow):
    """A node with "Reports editing" (Edit on "reports/") and "Final locked" (deny Edit on "reports/final/")."""
    reports, final = store(acme, "reports/", "reports/final/")
    allowing = Surface.objects.create(org=acme, name="Reports editing")
    SurfaceStorageItem.objects.create(surface=allowing, storage_file=reports, can_edit=ALLOW)
    denying = Surface.objects.create(org=acme, name="Final locked")
    SurfaceStorageItem.objects.create(surface=denying, storage_file=final, can_edit=DENY)
    TaskNode.objects.create(graph=flow, node_name="summarize").surface_list.set(
        [allowing, denying]
    )
    return denying


def _drop_the_deny_row(client, surface):
    return client.patch(
        reverse("surface-detail", args=[surface.pk]), {"storage_items": []}, format="json"
    )


def _delete(client, surface):
    return client.delete(reverse("surface-detail", args=[surface.pk]))


def _clear_the_deny_cell(client, surface):
    (item,) = SurfaceStorageItem.objects.filter(surface=surface)
    return client.patch(
        reverse("surface-detail", args=[surface.pk]),
        {"storage_items": [{"storage_file": item.storage_file_id, "can_edit": UNSET}]},
        format="json",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change",
    [_clear_the_deny_cell, _drop_the_deny_row, _delete],
    ids=["clear-deny-cell", "drop-deny-row", "delete"],
)
@pytest.mark.parametrize(
    ("caller", "allowed"),
    [pytest.param("viewer_client", False, id="viewer"), pytest.param("editor_client", True, id="editor")],
)
def test_a_shared_surface_giving_up_a_deny_needs_the_action_it_frees(
    request, surface_denying_inside_a_shared_allow, change, caller, allowed
):
    response = change(request.getfixturevalue(caller), surface_denying_inside_a_shared_allow)

    if allowed:
        assert response.status_code in (status.HTTP_200_OK, status.HTTP_204_NO_CONTENT), (
            response.content
        )
    else:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert SurfaceStorageItem.objects.filter(
            surface=surface_denying_inside_a_shared_allow, can_edit=DENY
        ).exists()


# Giving up a deny on a node or an agent is judged on its own: it needs the actions the
# deny held back, whatever the node's or agent's other surfaces allow (here none allows
# Edit on "reports/final/").


@pytest.fixture
def final_locked(acme, flow):
    """The folder "reports/final/", the shared surface "Final locked" denying Edit on it, and
    the flow giving Edit on "reports/"."""
    reports, final = store(acme, "reports/", "reports/final/")
    _flow_files_row(flow, reports, UPDATE)
    surface = Surface.objects.create(org=acme, name="Final locked")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=final, can_edit=DENY)
    return SimpleNamespace(final=final, surface=surface)


SAVERS = [
    pytest.param(READ, False, id="files-viewer"),
    pytest.param(READ | CREATE | UPDATE | DELETE, True, id="files-editor"),
]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("node_model", "route"),
    [
        pytest.param(AgentNode, "/api/agentnodes/", id="agent-node"),
        pytest.param(TaskNode, "/api/tasknodes/", id="task-node"),
    ],
)
@pytest.mark.parametrize(("files", "allowed"), SAVERS)
def test_taking_a_denying_surface_off_a_node_needs_what_the_deny_held_back(
    django_user_model, acme, flow, final_locked, node_model, route, files, allowed
):
    node = node_model.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([final_locked.surface])
    client = _agents_client(django_user_model, acme, files, f"detacher-{int(files)}@example.com")

    response = client.patch(f"{route}{node.pk}/", {"surface_list": []}, format="json")

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert not node.surface_list.exists()
    else:
        assert _refused_entities(response) == {("file", final_locked.final.pk, "final")}
        assert list(node.surface_list.all()) == [final_locked.surface]


@pytest.mark.django_db
@pytest.mark.parametrize(("files", "allowed"), SAVERS)
def test_unticking_a_deny_in_a_nodes_own_surface_needs_what_it_held_back(
    django_user_model, acme, flow, final_locked, files, allowed
):
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=node),
        storage_file=final_locked.final,
        can_edit=DENY,
    )
    client = _agents_client(django_user_model, acme, files, f"unticker-{int(files)}@example.com")

    response = client.patch(
        f"/api/tasknodes/{node.pk}/",
        {
            "inline_surface": {
                "storage_items": [{"storage_file": final_locked.final.pk, "can_edit": UNSET}]
            }
        },
        format="json",
    )

    stored_edit = InlineSurfaceStorageItem.objects.get(inline_surface__task_node=node).can_edit
    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert stored_edit == UNSET
    else:
        assert _refused_entities(response) == {("file", final_locked.final.pk, "final")}
        assert stored_edit == DENY


@pytest.mark.django_db
@pytest.mark.parametrize(("files", "allowed"), SAVERS)
def test_dropping_a_denying_default_surface_of_an_agent_needs_what_the_deny_held_back(
    django_user_model, acme, final_locked, files, allowed
):
    agent = AgentDefinition.objects.create(org=acme, name="Voice")
    AgentDefaultSurface.objects.create(
        agent_definition=agent, surface=final_locked.surface, place="realtime"
    )
    client = _agents_client(django_user_model, acme, files, f"dropper-{int(files)}@example.com")

    response = client.patch(
        reverse("agentdefinition-detail", args=[agent.pk]),
        {"default_surfaces": []},
        format="json",
    )

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert not AgentDefaultSurface.objects.filter(agent_definition=agent).exists()
    else:
        assert _refused_entities(response) == {("file", final_locked.final.pk, "final")}
        assert AgentDefaultSurface.objects.filter(agent_definition=agent).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("files", "allowed"),
    [
        pytest.param(READ, False, id="files-viewer"),
        pytest.param(READ | CREATE | UPDATE | DELETE, True, id="files-editor"),
    ],
)
def test_restoring_an_owned_surface_needs_what_it_gives_its_live_owners_chat_back(
    django_user_model, acme, report, files, allowed
):
    # Binning a surface removes the links live nodes and other agents hold to it, so its
    # live owner agent's realtime chat is what a restore gives its rows back to.
    agent = AgentDefinition.objects.create(org=acme, name="Clerk")
    surface = Surface.objects.create(org=acme, name="Report editing", owner_agent=agent)
    SurfaceStorageItem.objects.create(surface=surface, storage_file=report, can_edit=ALLOW)
    move_to_recycle_bin(surface, None)
    client = _agents_client(django_user_model, acme, files, f"restorer-{int(files)}@example.com")

    response = client.post(reverse("surface-restore", args=[surface.pk]))

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert Surface.objects.filter(pk=surface.pk).exists()
    else:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert not Surface.objects.filter(pk=surface.pk).exists()


@pytest.fixture
def node_back_from_the_bin_listing_a_binned_surface(acme, flow, report):
    """Task node "summarize" lists "Report editing" (Edit on "report.csv"); binned with its
    flow, then the surface is binned and the flow restored: the node is live again and still
    lists the binned surface."""
    surface = Surface.objects.create(org=acme, name="Report editing")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=report, can_edit=ALLOW)
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([surface])
    move_to_recycle_bin(flow, None)
    move_to_recycle_bin(surface, None)
    RestoreService.restore(Graph.all_objects.get(pk=flow.pk))
    assert TaskNode.objects.filter(pk=node.pk).exists()
    return surface


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("files", "allowed"),
    [
        pytest.param(READ, False, id="files-viewer"),
        pytest.param(READ | CREATE | UPDATE | DELETE, True, id="files-editor"),
    ],
)
def test_restoring_a_surface_a_live_node_still_lists_needs_what_it_gives_the_node_back(
    django_user_model, acme, node_back_from_the_bin_listing_a_binned_surface, files, allowed
):
    surface = node_back_from_the_bin_listing_a_binned_surface
    client = _agents_client(django_user_model, acme, files, f"restorer-{int(files)}@example.com")

    response = client.post(reverse("surface-restore", args=[surface.pk]))

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert Surface.objects.filter(pk=surface.pk).exists()
    else:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert not Surface.objects.filter(pk=surface.pk).exists()


@pytest.mark.django_db
def test_a_bulk_restore_reports_a_surface_the_restorer_may_not_give_back_as_failed(
    django_user_model, acme, node_back_from_the_bin_listing_a_binned_surface
):
    surface = node_back_from_the_bin_listing_a_binned_surface
    client = _agents_client(django_user_model, acme, READ, "bulk-restorer@example.com")

    response = client.post(
        reverse("surface-bulk-restore"), {"ids": [surface.pk]}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["restored"] == []
    assert [failure["id"] for failure in response.json()["failed"]] == [surface.pk]
    assert not Surface.objects.filter(pk=surface.pk).exists()


def _agents_client(django_user_model, acme, files, email):
    role = make_role(
        acme,
        f"Agents {email}",
        **{
            ResourceType.FLOWS.value: int(EVERY_ACTION),
            ResourceType.SURFACES.value: int(EVERY_ACTION),
            ResourceType.AGENTS.value: int(EVERY_ACTION),
            ResourceType.FILES.value: int(files),
        },
    )
    return client_of(_member(django_user_model, acme, role, email), acme)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("files", "allowed"),
    [
        pytest.param(READ, False, id="files-viewer"),
        pytest.param(READ | CREATE | UPDATE | DELETE, True, id="files-editor"),
    ],
)
def test_binning_an_agent_whose_owned_surface_denies_under_another_surfaces_allow_needs_the_action(
    django_user_model, acme, flow, files, allowed
):
    reports, final = store(acme, "reports/", "reports/final/")
    agent = AgentDefinition.objects.create(org=acme, name="Clerk")
    owned = Surface.objects.create(org=acme, name="Final locked", owner_agent=agent)
    SurfaceStorageItem.objects.create(surface=owned, storage_file=final, can_edit=DENY)
    allowing = Surface.objects.create(org=acme, name="Reports editing")
    SurfaceStorageItem.objects.create(surface=allowing, storage_file=reports, can_edit=ALLOW)
    TaskNode.objects.create(graph=flow, node_name="summarize").surface_list.set([owned, allowing])
    client = _agents_client(django_user_model, acme, files, f"agents-{int(files)}@example.com")

    response = client.delete(reverse("agentdefinition-detail", args=[agent.pk]))

    if allowed:
        assert response.status_code == status.HTTP_204_NO_CONTENT, response.content
    else:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert AgentDefinition.objects.filter(pk=agent.pk).exists()
        assert Surface.objects.filter(pk=owned.pk).exists()


@pytest.fixture
def folder_surface(acme, folder_with_a_hidden_file):
    """A shared surface granting Edit on the folder "finance/"."""
    surface = Surface.objects.create(org=acme, name="Finance editing")
    SurfaceStorageItem.objects.create(
        surface=surface, storage_file=folder_with_a_hidden_file, can_edit=ALLOW
    )
    return surface


# ---- copy, import -------------------------------------------------------------------


@pytest.mark.django_db
def test_an_agent_copy_warns_about_rows_of_an_owned_surface_it_drops(
    agent_editor_client, acme, report
):
    agent = AgentDefinition.objects.create(name="Clerk", org=acme)
    owned = Surface.objects.create(org=acme, name="Clerk files", owner_agent=agent)
    SurfaceStorageItem.objects.create(
        surface=owned, storage_file=report, can_view=ALLOW, can_edit=ALLOW
    )

    response = agent_editor_client.post(
        reverse("agentdefinition-copy", args=[agent.pk]), {}, format="json"
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert [warning["actions"] for warning in response.json()["warnings"]] == [["edit"]]


@pytest.mark.django_db
def test_a_copied_flow_keeps_its_agent_nodes_surfaces_whatever_they_give(
    viewer_client, flow, finance
):
    # The copy's rows are lowered to what the copier holds, so a surface asking more than
    # they hold refuses nothing, and the node's own surface is copied unchanged.
    _flow_files_row(flow, finance.folder, READ | UPDATE)
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([finance.surface])
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=node),
        storage_file=finance.folder,
        can_edit=ALLOW,
    )

    response = viewer_client.post(reverse("graphs-copy", args=[flow.pk]), {}, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.content
    copied = TaskNode.objects.get(graph_id=response.data["id"])
    assert list(copied.surface_list.all()) == [finance.surface]
    assert list(
        InlineSurfaceStorageItem.objects.filter(inline_surface__task_node=copied).values_list(
            "storage_file_id", "can_view", "can_edit"
        )
    ) == [(finance.folder.pk, UNSET, ALLOW)]
    assert _stored(response.data["id"]) == {finance.folder.pk: int(READ)}


@pytest.mark.django_db
def test_copying_it_passes_for_a_copier_holding_the_surface_rows(
    admin_client, flow, folder_surface
):
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([folder_surface])

    response = admin_client.post(reverse("graphs-copy", args=[flow.pk]), {}, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.content
    copied = TaskNode.objects.get(graph_id=response.data["id"])
    assert list(copied.surface_list.all()) == [folder_surface]


# ---- an agent's default surfaces (realtime) -------------------------------------------


@pytest.fixture
def agent_editor_client(django_user_model, acme):
    role = make_role(
        acme,
        "Agent editor",
        **{
            ResourceType.AGENTS.value: int(READ | CREATE | UPDATE),
            ResourceType.SURFACES.value: int(READ | CREATE | UPDATE),
            ResourceType.FILES.value: int(READ),
        },
    )
    return client_of(_member(django_user_model, acme, role, "agent-editor@example.com"), acme)


@pytest.fixture
def editing_surface(acme, report):
    """A shared surface granting Edit on "report.csv"."""
    surface = Surface.objects.create(org=acme, name="Report editing")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=report, can_edit=ALLOW)
    return surface


@pytest.mark.django_db
def test_setting_a_default_surface_with_rows_the_caller_lacks_is_refused(
    agent_editor_client, acme, editing_surface, report
):
    agent = AgentDefinition.objects.create(name="Voice", org=acme)

    response = agent_editor_client.patch(
        reverse("agentdefinition-detail", args=[agent.pk]),
        {"default_surfaces": [{"surface": editing_surface.pk, "place": "realtime"}]},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "file", "id": report.pk, "name": "report.csv", "action": "update"}
    ]
    assert not AgentDefaultSurface.objects.filter(agent_definition=agent).exists()


@pytest.mark.django_db
def test_resaving_unchanged_default_surfaces_passes(agent_editor_client, acme, editing_surface):
    agent = AgentDefinition.objects.create(name="Voice", org=acme)
    AgentDefaultSurface.objects.create(
        agent_definition=agent, surface=editing_surface, place="realtime"
    )

    response = agent_editor_client.patch(
        reverse("agentdefinition-detail", args=[agent.pk]),
        {
            "description": "answers calls",
            "default_surfaces": [{"surface": editing_surface.pk, "place": "realtime"}],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content


@pytest.mark.django_db
def test_moving_a_default_surface_from_flows_to_realtime_is_checked(
    agent_editor_client, acme, editing_surface, report
):
    agent = AgentDefinition.objects.create(name="Voice", org=acme)
    AgentDefaultSurface.objects.create(agent_definition=agent, surface=editing_surface, place="flow")

    response = agent_editor_client.patch(
        reverse("agentdefinition-detail", args=[agent.pk]),
        {"default_surfaces": [{"surface": editing_surface.pk, "place": "realtime"}]},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "file", "id": report.pk, "name": "report.csv", "action": "update"}
    ]
    assert AgentDefaultSurface.objects.get(agent_definition=agent).place == "flow"


@pytest.mark.django_db
def test_handing_a_surface_to_a_new_owner_agent_checks_the_rows_its_chat_gets(
    agent_editor_client, acme, editing_surface, report
):
    agent = AgentDefinition.objects.create(name="Voice", org=acme)

    response = agent_editor_client.patch(
        reverse("surface-detail", args=[editing_surface.pk]),
        {"owner_agent": agent.pk},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "file", "id": report.pk, "name": "report.csv", "action": "update"}
    ]
    editing_surface.refresh_from_db()
    assert editing_surface.owner_agent_id is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("files", "allowed"),
    [
        pytest.param(READ, False, id="files-viewer"),
        pytest.param(READ | CREATE | UPDATE | DELETE, True, id="files-editor"),
    ],
)
@pytest.mark.parametrize("new_owner", ["none", "another-agent"])
def test_taking_a_denying_surface_from_its_owner_agent_needs_what_the_deny_held_back(
    django_user_model, acme, files, allowed, new_owner
):
    reports, final = store(acme, "reports/", "reports/final/")
    agent = AgentDefinition.objects.create(org=acme, name="Clerk")
    allowing = Surface.objects.create(org=acme, name="Reports editing")
    SurfaceStorageItem.objects.create(surface=allowing, storage_file=reports, can_edit=ALLOW)
    AgentDefaultSurface.objects.create(agent_definition=agent, surface=allowing, place="realtime")
    owned = Surface.objects.create(org=acme, name="Final locked", owner_agent=agent)
    SurfaceStorageItem.objects.create(surface=owned, storage_file=final, can_edit=DENY)
    other = AgentDefinition.objects.create(org=acme, name="Archivist")
    client = _agents_client(django_user_model, acme, files, f"owner-{int(files)}@example.com")

    response = client.patch(
        reverse("surface-detail", args=[owned.pk]),
        {"owner_agent": None if new_owner == "none" else other.pk},
        format="json",
    )

    owned.refresh_from_db()
    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert owned.owner_agent_id == (None if new_owner == "none" else other.pk)
    else:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert owned.owner_agent_id == agent.pk


# ---- import of surfaces with rows the importer lacks -----------------------------------


def _import(client, route, acme, entity_type, entity):
    exported = (
        ExportService(entity_registry)
        .export_entities(
            entity_type, [entity.pk], org_id=acme.pk, policy=UNRESTRICTED_EXPORT_POLICY
        )
        .data
    )
    return client.post(
        reverse(route),
        {"file": data_to_json_file(data=exported, filename="export.json")},
        format="multipart",
    )


@pytest.mark.django_db
@pytest.mark.parametrize("importer, reuses_the_surface", [("viewer", False), ("admin", True)])
def test_an_imported_flow_reuses_a_matching_surface_only_for_an_importer_holding_its_rows(
    importer, reuses_the_surface, request, acme, flow, folder_surface
):
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([folder_surface])

    response = _import(
        request.getfixturevalue(f"{importer}_client"),
        "graphs-import-entity",
        acme,
        EntityType.GRAPH,
        flow,
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    [attached] = TaskNode.objects.exclude(graph=flow).get().surface_list.all()
    assert (attached.pk == folder_surface.pk) is reuses_the_surface
    assert SurfaceStorageItem.objects.filter(surface=attached).exists() is reuses_the_surface


@pytest.mark.django_db
@pytest.mark.parametrize(
    "importer, reuses_the_surface", [("agent_editor", False), ("admin", True)]
)
def test_an_imported_agent_reuses_a_default_surface_only_for_an_importer_holding_its_rows(
    importer, reuses_the_surface, request, acme, editing_surface
):
    agent = AgentDefinition.objects.create(name="Voice", org=acme)
    AgentDefaultSurface.objects.create(
        agent_definition=agent, surface=editing_surface, place="realtime"
    )

    response = _import(
        request.getfixturevalue(f"{importer}_client"),
        "agentdefinition-import-entity",
        acme,
        EntityType.AGENT_DEFINITION,
        agent,
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = AgentDefinition.objects.exclude(pk=agent.pk).get()
    [default_row] = AgentDefaultSurface.objects.filter(agent_definition=imported)
    assert (default_row.surface_id == editing_surface.pk) is reuses_the_surface


@pytest.mark.django_db
def test_an_imported_flow_does_not_reuse_an_agent_whose_owned_surface_the_importer_lacks(
    django_user_model, acme, flow, report
):
    agent = AgentDefinition.objects.create(name="Clerk", org=acme)
    owned = Surface.objects.create(org=acme, name="Clerk files", owner_agent=agent)
    SurfaceStorageItem.objects.create(surface=owned, storage_file=report, can_edit=ALLOW)
    node = TaskNode.objects.create(graph=flow, node_name="summarize", agent_definition=agent)
    node.surface_list.set([owned])
    role = make_role(
        acme,
        "Flow and agent editor",
        **{
            ResourceType.FLOWS.value: int(EVERY_ACTION),
            ResourceType.AGENTS.value: int(READ | CREATE | UPDATE),
            ResourceType.SURFACES.value: int(READ | CREATE | UPDATE),
            ResourceType.FILES.value: int(READ),
        },
    )
    client = client_of(_member(django_user_model, acme, role, "flow-agent@example.com"), acme)

    response = _import(client, "graphs-import-entity", acme, EntityType.GRAPH, flow)

    assert response.status_code == status.HTTP_200_OK, response.content
    imported_node = TaskNode.objects.exclude(graph=flow).get()
    assert imported_node.agent_definition_id != agent.pk
    attached = list(imported_node.surface_list.all())
    assert owned not in attached
    assert not SurfaceStorageItem.objects.filter(surface__in=attached).exists()


@pytest.mark.django_db
def test_an_exported_and_imported_flow_carries_no_file_access_rows(admin_client, acme, flow, report):
    node = PythonNode.objects.create(graph=flow, node_name="code", python_code=_code())
    node.graph_storage_file_permissions.add(_flow_files_row(flow, report, READ))
    exported = (
        ExportService(entity_registry)
        .export_entities(
            EntityType.GRAPH, [flow.pk], org_id=acme.pk, policy=UNRESTRICTED_EXPORT_POLICY
        )
        .data
    )

    response = admin_client.post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=exported, filename="flow.json")},
        format="multipart",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = PythonNode.objects.exclude(graph=flow).get()
    assert not imported.graph_storage_file_permissions.exists()
    assert not GraphStorageFilePermission.objects.exclude(graph=flow).exists()
