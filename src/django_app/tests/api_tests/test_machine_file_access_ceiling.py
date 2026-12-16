"""The delegation ceiling: nobody can hand a machine a file action they do not hold.

The custom role "Files viewer" may view every file; "Files editor" may view, create,
edit and delete them. A machine is a code node, a File Extractor node, a surface, or the
surfaces a task or agent node gives its agent. Exercised over HTTP with the real services.
"""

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
from tables.models import Graph, PythonCode, StorageFile
from tables.models.graph_models import FileExtractorNode, PythonNode, TaskNode
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.restore_service import RestoreService
from tests.entity_permission_fixtures import client_of, give_rule, make_role, store
from tests.error_envelope import error_context, error_text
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
OTHER_CODE = {"code": "def main(): return 2", "entrypoint": "main"}
ALLOW, DENY, UNSET = "allow", "deny", "unset"
PYTHON_NODES = "/api/pythonnodes/"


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


def _python_node(flow, *rows):
    """A python node whose list holds `rows`: (file, {flag: value})."""
    access_list = NodeStorageAccessList.objects.create()
    for storage_file, flags in rows:
        NodeStorageAccessItem.objects.create(
            access_list=access_list, storage_file=storage_file, **flags
        )
    return PythonNode.objects.create(
        graph=flow, node_name="code", python_code=_code(), storage_access_list=access_list
    )


def _stored_rows(access_list):
    if access_list is None:
        return []
    return sorted(
        access_list.storage_items.values_list(
            "storage_file__path", "can_list", "can_view", "can_edit", "can_delete"
        )
    )


def _create_python_node(client, flow, *rows):
    return client.post(
        PYTHON_NODES,
        {"graph": flow.pk, "python_code": CODE, "storage_access_list": list(rows)},
        format="json",
    )


def _bulk_save(client, flow, **lists):
    flow.refresh_from_db()
    return client.post(
        reverse("graphs-save-flow", args=[flow.pk]),
        {"save_version": flow.save_version, **lists},
        format="json",
    )


# ---- rows added or widened ----------------------------------------------------------


@pytest.mark.django_db
def test_cannot_give_a_node_edit_on_a_file_the_saver_can_only_view(viewer_client, flow, report):
    response = _create_python_node(viewer_client, flow, _row(report, can_edit=ALLOW))

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "file", "id": report.pk, "name": "report.csv", "action": "update"}
    ]
    assert not PythonNode.objects.filter(graph=flow).exists()


@pytest.mark.django_db
def test_can_give_what_the_saver_holds(editor_client, flow, report):
    response = _create_python_node(
        editor_client, flow, _row(report, can_view=ALLOW, can_edit=ALLOW, can_delete=ALLOW)
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    node = PythonNode.objects.get(pk=response.data["id"])
    assert _stored_rows(node.storage_access_list) == [
        ("report.csv", UNSET, ALLOW, ALLOW, ALLOW)
    ]
    assert response.data["storage_access_list"] == [
        {
            "storage_file": report.pk,
            "can_list": UNSET,
            "can_view": ALLOW,
            "can_edit": ALLOW,
            "can_delete": ALLOW,
            "reference_names": {"storage_file": "report.csv"},
        }
    ]


@pytest.mark.django_db
def test_deny_and_unset_rows_are_always_allowed(viewer_client, flow, report):
    response = _create_python_node(
        viewer_client, flow, _row(report, can_list=UNSET, can_edit=DENY, can_delete=DENY)
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    node = PythonNode.objects.get(pk=response.data["id"])
    assert _stored_rows(node.storage_access_list) == [("report.csv", UNSET, UNSET, DENY, DENY)]


@pytest.mark.django_db
def test_folder_edit_row_needs_edit_on_everything_inside(
    editor_client, flow, folder_with_a_hidden_file
):
    response = _create_python_node(
        editor_client, flow, _row(folder_with_a_hidden_file, can_edit=ALLOW)
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert error_context(body)["denied_entities"] == [
        {
            "entity_type": "file",
            "id": folder_with_a_hidden_file.pk,
            "name": "finance",
            "action": "update",
        }
    ]
    assert error_context(body)["hidden_denied_count"] == 1


@pytest.mark.django_db
def test_a_folder_refusal_names_what_inside_the_saver_sees_and_counts_the_rest(
    editor_client, editor_role, acme, flow
):
    folder, hidden, viewable = store(acme, "payroll/", "payroll/a.csv", "payroll/b.csv")
    give_rule(editor_role, hidden, 0)
    give_rule(editor_role, viewable, READ)

    response = _create_python_node(editor_client, flow, _row(folder, can_edit=ALLOW))

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert error_context(body)["denied_entities"] == [
        {"entity_type": "file", "id": viewable.pk, "name": "b.csv", "action": "update"},
        {"entity_type": "file", "id": folder.pk, "name": "payroll", "action": "update"},
    ]
    assert error_context(body)["hidden_denied_count"] == 1


@pytest.mark.django_db
def test_a_folder_refused_itself_and_for_its_contents_is_counted_once(
    django_user_model, acme, flow
):
    # The saver may edit and create files by default. Inside "docs/" 20 files are view-only
    # to them; "zz/" is view-only and holds a file hidden from them. So "zz" is refused
    # edit itself and view for what it holds, past the 20 files that are named.
    role = _role(acme, "Docs editor", READ | CREATE | UPDATE)
    docs, *inside_docs = store(acme, "docs/", *[f"docs/a{number:02}.csv" for number in range(20)])
    for storage_file in inside_docs:
        give_rule(role, storage_file, READ)
    archive, sealed = store(acme, "zz/", "zz/sealed.csv")
    give_rule(role, archive, READ)
    give_rule(role, sealed, 0)
    client = client_of(_member(django_user_model, acme, role, "docs@example.com"), acme)

    response = _create_python_node(
        client,
        flow,
        _row(docs, can_edit=ALLOW),
        _row(archive, can_view=ALLOW, can_edit=ALLOW),
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert {entity["id"] for entity in error_context(body)["denied_entities"]} == {
        storage_file.pk for storage_file in inside_docs
    }
    # "docs" and "zz" are the two more items; the hidden "sealed.csv" is counted apart.
    assert (error_context(body)["more_denied_count"], error_context(body)["hidden_denied_count"]) == (2, 1)


@pytest.mark.django_db
def test_a_folder_row_of_two_actions_is_refused_when_an_item_inside_lacks_only_one(
    editor_client, editor_role, acme, flow
):
    # The item holds view, so only its missing edit may refuse the row: each action of the
    # row is checked on its own, not "some action held" for the whole row.
    folder, _, view_only = store(acme, "ledger/", "ledger/a.csv", "ledger/b.csv")
    give_rule(editor_role, view_only, READ)

    response = _create_python_node(
        editor_client, flow, _row(folder, can_view=ALLOW, can_edit=ALLOW)
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert error_context(body)["denied_entities"] == [
        {"entity_type": "file", "id": view_only.pk, "name": "b.csv", "action": "update"},
        {"entity_type": "file", "id": folder.pk, "name": "ledger", "action": "update"},
    ]
    assert error_context(body)["hidden_denied_count"] == 0
    assert not PythonNode.objects.filter(graph=flow).exists()


@pytest.mark.django_db
def test_giving_edit_on_a_folder_needs_create_on_the_folders_inside_it(
    django_user_model, acme, flow
):
    # Edit on a folder lets the node put new files anywhere under it, "contracts/archive/"
    # included, where the saver may edit but not create.
    folder, archive = store(acme, "contracts/", "contracts/archive/")
    role = _role(acme, "Contracts editor", READ)
    give_rule(role, folder, READ | CREATE | UPDATE)
    give_rule(role, archive, READ | UPDATE)
    client = client_of(_member(django_user_model, acme, role, "contracts@example.com"), acme)

    response = _create_python_node(client, flow, _row(folder, can_edit=ALLOW))

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "file", "id": archive.pk, "name": "archive", "action": "create"},
        {"entity_type": "file", "id": folder.pk, "name": "contracts", "action": "create"},
    ]
    assert not PythonNode.objects.filter(graph=flow).exists()


@pytest.mark.django_db
def test_files_of_another_org_under_the_same_folder_path_are_never_counted_or_named(
    django_user_model, acme, beta, flow
):
    # Files are out of reach by default and the folder's rule gives what lies inside it, so
    # a file of the other organization, were it counted, would lack every action.
    role = _role(acme, "Payroll keeper", 0)
    folder, hidden, viewable = store(acme, "payroll/", "payroll/a.csv", "payroll/b.csv")
    give_rule(role, folder, READ | CREATE | UPDATE | DELETE)
    give_rule(role, hidden, 0)
    give_rule(role, viewable, READ)
    store(beta, "payroll/", "payroll/a.csv", "payroll/c.csv")
    keeper = client_of(_member(django_user_model, acme, role, "payroll-keeper@example.com"), acme)

    response = _create_python_node(keeper, flow, _row(folder, can_edit=ALLOW))

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert error_context(body)["denied_entities"] == [
        {"entity_type": "file", "id": viewable.pk, "name": "b.csv", "action": "update"},
        {"entity_type": "file", "id": folder.pk, "name": "payroll", "action": "update"},
    ]
    assert error_context(body)["hidden_denied_count"] == 1


@pytest.fixture
def hr_folder(acme, viewer_role):
    """The folder "hr/" the viewer may view, holding a file their own rule hides."""
    folder, _, salaries = store(acme, "hr/", "hr/handbook.pdf", "hr/salaries.xlsx")
    give_rule(viewer_role, salaries, 0)
    return folder


@pytest.mark.django_db
@pytest.mark.parametrize("flag", ["can_view", "can_list"])
def test_giving_view_or_list_on_a_folder_needs_view_on_everything_inside(
    flag, viewer_client, flow, hr_folder
):
    response = _create_python_node(viewer_client, flow, _row(hr_folder, **{flag: ALLOW}))

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert error_context(body)["denied_entities"] == [
        {"entity_type": "file", "id": hr_folder.pk, "name": "hr", "action": "read"}
    ]
    assert error_context(body)["hidden_denied_count"] == 1
    assert "salaries" not in response.content.decode()
    assert not PythonNode.objects.filter(graph=flow).exists()


@pytest.mark.django_db
def test_a_saver_who_sees_everything_inside_may_give_view_on_the_folder(
    editor_client, flow, hr_folder
):
    response = _create_python_node(editor_client, flow, _row(hr_folder, can_view=ALLOW))

    assert response.status_code == status.HTTP_201_CREATED, response.content


@pytest.mark.django_db
def test_an_unchanged_folder_view_row_is_not_checked_again(viewer_client, flow, hr_folder):
    node = _python_node(flow, (hr_folder, {"can_view": ALLOW}))

    response = viewer_client.patch(
        f"{PYTHON_NODES}{node.pk}/",
        {"node_name": "renamed", "storage_access_list": [_row(hr_folder, can_view=ALLOW)]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content


@pytest.mark.django_db
def test_superadmin_passes(superadmin, acme, flow, folder_with_a_hidden_file):
    response = _create_python_node(
        client_of(superadmin, acme),
        flow,
        _row(folder_with_a_hidden_file, can_view=ALLOW, can_edit=ALLOW, can_delete=ALLOW),
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content


# ---- code under granted rows ------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("entry", ["viewset", "bulk_save"])
def test_changing_code_under_a_granted_row_needs_every_granted_action(
    entry, viewer_client, flow, report
):
    node = _python_node(flow, (report, {"can_view": ALLOW, "can_delete": ALLOW}))

    if entry == "viewset":
        response = viewer_client.patch(
            f"{PYTHON_NODES}{node.pk}/", {"python_code": OTHER_CODE}, format="json"
        )
    else:
        response = _bulk_save(
            viewer_client,
            flow,
            python_node_list=[{"id": node.pk, "graph": flow.pk, "python_code": OTHER_CODE}],
        )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "file", "id": report.pk, "name": "report.csv", "action": "delete"}
    ]
    node.python_code.refresh_from_db()
    assert node.python_code.code == CODE["code"]


@pytest.mark.django_db
def test_changing_a_node_name_needs_nothing_extra(viewer_client, flow, report):
    node = _python_node(flow, (report, {"can_view": ALLOW, "can_delete": ALLOW}))

    response = viewer_client.patch(
        f"{PYTHON_NODES}{node.pk}/", {"node_name": "renamed", "python_code": CODE}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    node.refresh_from_db()
    assert node.node_name == "renamed"
    assert _stored_rows(node.storage_access_list) == [("report.csv", UNSET, ALLOW, UNSET, ALLOW)]


@pytest.mark.django_db
def test_a_hidden_file_row_keeps_saving_and_shows_its_name(
    viewer_client, viewer_role, flow, report
):
    node = _python_node(flow, (report, {"can_edit": DENY}))
    give_rule(viewer_role, report, 0)

    response = viewer_client.patch(
        f"{PYTHON_NODES}{node.pk}/",
        {"storage_access_list": [_row(report, can_edit=DENY)]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    # A file the caller cannot view reads as null, its path named.
    assert response.data["storage_access_list"][0]["storage_file"] is None
    assert response.data["storage_access_list"][0]["reference_names"] == {
        "storage_file": "report.csv"
    }
    node.refresh_from_db()
    assert _stored_rows(node.storage_access_list) == [("report.csv", UNSET, UNSET, DENY, UNSET)]


@pytest.mark.django_db
def test_a_patch_of_list_rows_answers_with_the_new_rows_and_content_hash(
    editor_client, flow, report
):
    node = _python_node(flow, (report, {"can_view": ALLOW}))
    hash_before = node.content_hash

    response = editor_client.patch(
        f"{PYTHON_NODES}{node.pk}/",
        {"storage_access_list": [_row(report, can_view=ALLOW, can_edit=ALLOW)]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert [row["can_edit"] for row in response.data["storage_access_list"]] == [ALLOW]
    stored_hash = PythonNode.objects.get(pk=node.pk).content_hash
    assert response.data["content_hash"] == stored_hash
    assert stored_hash != hash_before


@pytest.mark.django_db
def test_a_file_of_another_org_never_lands_in_a_list(editor_client, flow, beta):
    foreign = store(beta, "foreign.csv")[0]

    response = _create_python_node(editor_client, flow, _row(foreign, can_view=ALLOW))

    assert response.status_code == status.HTTP_201_CREATED, response.content
    node = PythonNode.objects.get(pk=response.data["id"])
    assert _stored_rows(node.storage_access_list) == []


# ---- File Extractor, size ---------------------------------------------------------


@pytest.mark.django_db
def test_file_extractor_list_rejects_edit_and_delete(admin_client, flow, report):
    response = admin_client.post(
        "/api/file-extractor-nodes/",
        {
            "graph": flow.pk,
            "storage_access_list": [_row(report, can_view=ALLOW, can_edit=ALLOW, can_delete=DENY)],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    message = error_text(response.json())
    assert "This node can only view files." in message
    assert "can_edit" in message and "can_delete" in message and "can_view" not in message
    assert not FileExtractorNode.objects.filter(graph=flow).exists()


@pytest.mark.django_db
def test_list_over_the_size_limit_is_refused_at_save(admin_client, acme, flow):
    files = store(acme, *(f"single-file-number-{index:03}.csv" for index in range(80)))

    response = _create_python_node(
        admin_client, flow, *(_row(storage_file, can_view=ALLOW) for storage_file in files)
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert "Too many single files" in response.content.decode()
    assert not PythonNode.objects.filter(graph=flow).exists()


# ---- surfaces -----------------------------------------------------------------------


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
def test_inline_surface_rows_are_checked_in_bulk_save(viewer_client, flow, report):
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

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert InlineSurfaceStorageItem.objects.filter(storage_file=final, can_edit=DENY).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("given_through", ["own surface", "attached surface"])
def test_a_row_another_surface_of_the_node_already_covers_still_needs_its_action(
    acme, viewer_client, flow, given_through
):
    # Judged with the node's other rows only, it would pass under "Reports editing" and
    # keep giving edit on "reports/final.csv" once that surface's allow is taken away.
    reports, final = store(acme, "reports/", "reports/final.csv")
    shared = Surface.objects.create(org=acme, name="Reports editing")
    SurfaceStorageItem.objects.create(surface=shared, storage_file=reports, can_edit=ALLOW)
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([shared])
    if given_through == "own surface":
        change = {"inline_surface": {"storage_items": [_row(final, can_edit=ALLOW)]}}
    else:
        final_editing = Surface.objects.create(org=acme, name="Final editing")
        SurfaceStorageItem.objects.create(
            surface=final_editing, storage_file=final, can_edit=ALLOW
        )
        change = {"surface_list": [shared.pk, final_editing.pk]}

    response = viewer_client.patch(f"/api/tasknodes/{node.pk}/", change, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["denied_entities"] == [
        {"entity_type": "file", "id": final.pk, "name": "final.csv", "action": "update"}
    ]
    assert list(node.surface_list.all()) == [shared]
    assert not InlineSurfaceStorageItem.objects.filter(storage_file=final).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("list_of", ["surface", "python node"])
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
        response = _create_python_node(admin_client, flow, _row(odd, can_view=ALLOW))
        list_field = "storage_access_list"
        stored = NodeStorageAccessItem.objects.filter(storage_file=odd)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert error_text(response.json()) == (
        f'{list_field}.0.storage_file: Invalid pk "{odd.pk}" - object does not exist.'
    )
    assert not stored.exists()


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


@pytest.mark.django_db
@pytest.mark.parametrize("change", [_drop_the_deny_row, _delete], ids=["drop-deny-row", "delete"])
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


@pytest.mark.django_db
def test_attaching_a_surface_granting_edit_on_a_folder_the_caller_cannot_edit_is_refused(
    editor_client, flow, folder_surface
):
    node = TaskNode.objects.create(graph=flow, node_name="summarize")

    response = editor_client.patch(
        f"/api/tasknodes/{node.pk}/", {"surface_list": [folder_surface.pk]}, format="json"
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_context(response.json())["hidden_denied_count"] == 1
    assert not node.surface_list.exists()


@pytest.mark.django_db
def test_resaving_a_node_with_an_unchanged_surface_passes(editor_client, flow, folder_surface):
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([folder_surface])

    response = _bulk_save(
        editor_client,
        flow,
        task_node_list=[
            {
                "id": node.pk,
                "graph": flow.pk,
                "node_name": "renamed",
                "surface_list": [folder_surface.pk],
                "inline_surface": None,
            }
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content


@pytest.mark.django_db
def test_attaching_the_surface_passes_for_a_caller_holding_edit(
    django_user_model, acme, flow, folder_surface
):
    holder = make_role(
        acme,
        "Files keeper",
        **{
            ResourceType.FLOWS.value: int(EVERY_ACTION),
            ResourceType.SURFACES.value: int(READ | UPDATE),
            ResourceType.FILES.value: int(READ | CREATE | UPDATE),
        },
    )
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    client = client_of(
        _member(django_user_model, acme, holder, "files-keeper@example.com"), acme
    )

    response = client.patch(
        f"/api/tasknodes/{node.pk}/", {"surface_list": [folder_surface.pk]}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert list(node.surface_list.all()) == [folder_surface]


# ---- copy, import -------------------------------------------------------------------


@pytest.mark.django_db
def test_copy_drops_rows_the_copier_does_not_hold_and_reports_them(viewer_client, flow, report):
    _python_node(flow, (report, {"can_view": ALLOW, "can_edit": DENY, "can_delete": ALLOW}))

    response = viewer_client.post(reverse("graphs-copy", args=[flow.pk]), {}, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.content
    copied = PythonNode.objects.get(graph_id=response.data["id"])
    assert _stored_rows(copied.storage_access_list) == [("report.csv", UNSET, ALLOW, DENY, UNSET)]
    assert response.json()["warnings"] == [
        {
            "type": "file_access_dropped",
            "path": "report.csv",
            "source": "code",
            "actions": ["delete"],
            "message": "Dropped delete on 'report.csv' in 'code' \N{EM DASH} you do not hold it",
        }
    ]


@pytest.mark.django_db
def test_a_copy_by_a_full_holder_has_no_warnings(admin_client, flow, report):
    _python_node(flow, (report, {"can_view": ALLOW, "can_delete": ALLOW}))

    response = admin_client.post(reverse("graphs-copy", args=[flow.pk]), {}, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert response.json()["warnings"] == []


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
def test_copying_a_node_whose_attached_surface_grants_what_the_copier_lacks_is_refused(
    editor_client, flow, folder_surface
):
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([folder_surface])
    flows_before = Graph.objects.count()

    response = editor_client.post(reverse("graphs-copy", args=[flow.pk]), {}, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert "Finance editing" in error_text(response.json())
    assert error_context(response.json())["hidden_denied_count"] == 1
    assert Graph.objects.count() == flows_before


@pytest.mark.django_db
def test_a_copy_refusal_counts_a_hidden_file_reached_through_two_surfaces_once(
    editor_client, acme, flow, folder_surface, folder_with_a_hidden_file
):
    second = Surface.objects.create(org=acme, name="Finance review")
    SurfaceStorageItem.objects.create(
        surface=second, storage_file=folder_with_a_hidden_file, can_edit=ALLOW
    )
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([folder_surface, second])

    response = editor_client.post(reverse("graphs-copy", args=[flow.pk]), {}, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert error_context(body)["hidden_denied_count"] == 1
    assert "Finance editing" in error_text(body) and "Finance review" in error_text(body)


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
    _python_node(flow, (report, {"can_view": ALLOW}))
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
    assert imported.storage_access_list is None


# ---- content hash -------------------------------------------------------------------


@pytest.mark.django_db
def test_the_content_hash_follows_the_rows_of_the_list_not_its_id(flow, report):
    node = _python_node(flow, (report, {"can_view": ALLOW}))
    original_hash = node.content_hash

    node.storage_access_list = NodeStorageAccessList.objects.create()
    NodeStorageAccessItem.objects.create(
        access_list=node.storage_access_list, storage_file=report, can_view=ALLOW
    )
    node.save()
    same_rows_hash = PythonNode.objects.get(pk=node.pk).content_hash
    node.storage_access_list.storage_items.update(can_view=DENY)
    edited_rows_hash = PythonNode.objects.get(pk=node.pk).content_hash

    assert same_rows_hash == original_hash
    assert edited_rows_hash != original_hash
