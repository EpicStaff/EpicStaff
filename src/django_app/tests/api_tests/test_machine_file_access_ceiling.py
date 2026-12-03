"""The delegation ceiling: nobody can hand a machine a file action they do not hold.

The custom role "Files viewer" may view every file; "Files editor" may view, create,
edit and delete them. A machine is a code node, a File Extractor node, a surface, or the
surfaces a task or agent node gives its agent. Exercised over HTTP with the real services.
"""

import pytest
from agents.models.surface_models import Surface, SurfaceStorageItem
from django.urls import reverse
from rest_framework import status

from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.models import Graph, PythonCode
from tables.models.graph_models import FileExtractorNode, PythonNode, TaskNode
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tables.services.machine_file_access.ceiling import DroppedFileAccess, MachineFileAccessCeiling
from tests.entity_permission_fixtures import client_of, give_rule, make_role, store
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
    assert response.json()["denied_entities"] == [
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
    assert body["denied_entities"] == []
    assert body["hidden_denied_count"] == 1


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
    assert response.json()["denied_entities"] == [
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
    assert response.data["storage_access_list"][0]["storage_file"] == report.pk
    assert response.data["storage_access_list"][0]["reference_names"] == {
        "storage_file": "report.csv"
    }
    node.refresh_from_db()
    assert _stored_rows(node.storage_access_list) == [("report.csv", UNSET, UNSET, DENY, UNSET)]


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
    message = response.json()["message"]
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
    assert response.json()["denied_entities"] == [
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
    assert response.json()["denied_entities"][0]["id"] == report.pk
    assert not TaskNode.objects.filter(graph=flow).exists()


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
    assert response.json()["hidden_denied_count"] == 1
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
def test_copy_drops_rows_the_copier_does_not_hold_and_reports_them(
    viewer_client, viewer, acme, flow, report
):
    _python_node(flow, (report, {"can_view": ALLOW, "can_edit": DENY, "can_delete": ALLOW}))

    response = viewer_client.post(reverse("graphs-copy", args=[flow.pk]), {}, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.content
    copied = PythonNode.objects.get(graph_id=response.data["id"])
    assert _stored_rows(copied.storage_access_list) == [("report.csv", UNSET, ALLOW, DENY, UNSET)]
    ceiling = MachineFileAccessCeiling(EntityPermissionResolver.for_user(viewer, acme.pk))
    assert ceiling.held_subset([("report.csv", "file", UNSET, ALLOW, DENY, ALLOW)]) == (
        [("report.csv", "file", UNSET, ALLOW, DENY, UNSET)],
        [DroppedFileAccess(path="report.csv", flags=("can_delete",))],
    )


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
