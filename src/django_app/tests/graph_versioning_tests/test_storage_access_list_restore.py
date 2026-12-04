"""Flow versions keep each node's file access: a restore brings it back under the delegation ceiling.

The custom role "Files viewer" may view every file; "Files editor" may view, create, edit
and delete them. A restore is judged per machine, against the node of the same type and
uuid, as a save of that node is: it is refused when it makes reachable a file action the
restorer does not hold (a new allow, a deny taken away from under an allow, or every row
of a list whose code the restore changes). What it removes needs nothing. A flow made
from a version keeps only what its creator may hand out and says what it dropped.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from agents.models.surface_models import (
    InlineSurface,
    InlineSurfaceStorageItem,
    Surface,
    SurfaceStorageItem,
)
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.graph_versioning.services import GraphVersioningService
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.models import Graph, PythonCode, StorageFile
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    PythonNode,
    StartNode,
    TaskNode,
)
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tables.services.machine_file_access.ceiling import _ceiling_for_user
from tables.services.machine_file_access.copying import _FileAccessCopy
from tables.services.machine_file_access.errors import MachineFileAccessDeniedError
from tables.services.machine_file_access.versions import _VersionFileAccess
from tests.entity_permission_fixtures import client_of, make_role, store
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE = Permission.READ, Permission.CREATE, Permission.UPDATE, Permission.DELETE
EVERY_ACTION = READ | CREATE | UPDATE | DELETE | Permission.EXPORT | Permission.USE
ALLOW, DENY, UNSET = "allow", "deny", "unset"


def _user_with_files(django_user_model, org, files, email):
    role = make_role(
        org,
        f"Files {email}",
        **{
            ResourceType.FLOWS.value: int(EVERY_ACTION),
            ResourceType.SURFACES.value: int(EVERY_ACTION),
            ResourceType.FILES.value: int(files),
        },
    )
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


@pytest.fixture
def viewer(django_user_model, acme):
    return _user_with_files(django_user_model, acme, READ, "files-viewer@example.com")


@pytest.fixture
def editor(django_user_model, acme):
    return _user_with_files(
        django_user_model, acme, READ | CREATE | UPDATE | DELETE, "files-editor@example.com"
    )


@pytest.fixture
def flow(acme):
    graph = Graph.objects.create(name="versioned-files", org=acme)
    StartNode.objects.create(graph=graph, variables={})
    return graph


@pytest.fixture
def report(acme):
    return store(acme, "report.csv")[0]


@pytest.fixture
def notes(acme):
    return store(acme, "notes.txt")[0]


def _code():
    return PythonCode.objects.create(code="def main(): return 1", entrypoint="main")


def _list(*rows):
    """A list holding `rows`: (file, {flag: value})."""
    access_list = NodeStorageAccessList.objects.create()
    for storage_file, flags in rows:
        NodeStorageAccessItem.objects.create(
            access_list=access_list, storage_file=storage_file, **flags
        )
    return access_list


def _python_node(flow, *rows):
    return PythonNode.objects.create(
        graph=flow, node_name="code", python_code=_code(), storage_access_list=_list(*rows)
    )


def _rows(access_list):
    if access_list is None:
        return []
    return sorted(
        access_list.storage_items.values_list(
            "storage_file__path", "can_list", "can_view", "can_edit", "can_delete"
        )
    )


def _inline_rows(task_node):
    return sorted(
        InlineSurfaceStorageItem.objects.filter(inline_surface__task_node=task_node).values_list(
            "storage_file__path", "can_list", "can_view", "can_edit", "can_delete"
        )
    )


def _save(flow):
    return GraphVersioningService().save_version(graph=flow, name="with files")


def _restore(version, user):
    version.graph.refresh_from_db()
    return GraphVersioningService().restore_version(
        version, expected_save_version=version.graph.save_version, user=user
    )


@pytest.mark.django_db
def test_restore_brings_node_file_lists_back(flow, editor, report, notes):
    _python_node(flow, (report, {"can_view": ALLOW, "can_edit": ALLOW}))
    ClassificationDecisionTableNode.objects.create(
        graph=flow,
        node_name="table",
        pre_python_code=_code(),
        post_python_code=_code(),
        pre_storage_access_list=_list((report, {"can_view": ALLOW})),
        post_storage_access_list=_list((notes, {"can_delete": DENY})),
    )
    task = TaskNode.objects.create(graph=flow, node_name="summarize")
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=task),
        storage_file=notes,
        can_list=ALLOW,
        can_edit=DENY,
    )
    version = _save(flow)
    NodeStorageAccessItem.objects.all().delete()
    InlineSurfaceStorageItem.objects.all().delete()

    _restore(version, editor)

    python_node = PythonNode.objects.get(graph=flow)
    table = ClassificationDecisionTableNode.objects.get(graph=flow)
    assert _rows(python_node.storage_access_list) == [
        ("report.csv", UNSET, ALLOW, ALLOW, UNSET)
    ]
    assert _rows(table.pre_storage_access_list) == [("report.csv", UNSET, ALLOW, UNSET, UNSET)]
    assert _rows(table.post_storage_access_list) == [("notes.txt", UNSET, UNSET, UNSET, DENY)]
    assert _inline_rows(TaskNode.objects.get(graph=flow)) == [
        ("notes.txt", ALLOW, UNSET, DENY, UNSET)
    ]
    # The stored form: the key repeats the node's field, each row names its file by id
    # under the key a node's row has on the wire.
    (snapshot_python_node,) = [
        node for node in version.snapshot["nodes"] if node["node_type"] == "PythonNode"
    ]
    assert snapshot_python_node["storage_access_list"] == [
        {
            "storage_file": report.pk,
            "can_list": UNSET,
            "can_view": ALLOW,
            "can_edit": ALLOW,
            "can_delete": UNSET,
        }
    ]


@pytest.mark.django_db
def test_a_version_saved_with_the_earlier_row_key_restores_its_rows(flow, editor, report):
    _python_node(flow, (report, {"can_view": ALLOW}))
    version = _save(flow)
    for node in version.snapshot["nodes"]:
        for row in node.get("storage_access_list") or []:
            row["storage_file_id"] = row.pop("storage_file")
    version.save(update_fields=["snapshot"])
    NodeStorageAccessItem.objects.all().delete()

    _restore(version, editor)

    assert _rows(PythonNode.objects.get(graph=flow).storage_access_list) == [
        ("report.csv", UNSET, ALLOW, UNSET, UNSET)
    ]


@pytest.mark.django_db
def test_restore_is_refused_when_the_restorer_lacks_a_restored_file_action(
    flow, viewer, report
):
    _python_node(flow, (report, {"can_view": ALLOW, "can_edit": ALLOW}))
    version = _save(flow)
    NodeStorageAccessItem.objects.all().delete()

    with pytest.raises(MachineFileAccessDeniedError):
        _restore(version, viewer)

    assert _rows(PythonNode.objects.get(graph=flow).storage_access_list) == []


@pytest.mark.django_db
def test_restore_removing_a_row_the_restorer_lacks_passes_and_the_row_is_gone(
    flow, viewer, report
):
    node = _python_node(flow)
    version = _save(flow)
    NodeStorageAccessItem.objects.create(
        access_list=node.storage_access_list, storage_file=report, can_edit=ALLOW
    )

    _restore(version, viewer)

    assert _rows(PythonNode.objects.get(graph=flow).storage_access_list) == []


@pytest.mark.django_db
def test_a_restore_changing_nothing_passes_for_a_user_lacking_the_granted_actions(
    flow, viewer, report
):
    _python_node(flow, (report, {"can_edit": ALLOW, "can_delete": ALLOW}))
    version = _save(flow)

    _restore(version, viewer)

    assert _rows(PythonNode.objects.get(graph=flow).storage_access_list) == [
        ("report.csv", UNSET, UNSET, ALLOW, ALLOW)
    ]


@pytest.mark.django_db
def test_a_restore_changing_code_under_a_granted_row_the_restorer_lacks_is_refused(
    flow, viewer, report
):
    node = _python_node(flow, (report, {"can_edit": ALLOW}))
    version = _save(flow)
    PythonCode.objects.filter(pk=node.python_code_id).update(code="def main(): return 2")

    with pytest.raises(MachineFileAccessDeniedError):
        _restore(version, viewer)

    assert PythonNode.objects.get(graph=flow).python_code.code == "def main(): return 2"


@pytest.mark.django_db
def test_a_restore_removing_a_deny_row_under_a_shared_allow_is_refused(acme, flow, viewer):
    reports, final = store(acme, "reports/", "reports/final/")
    surface = Surface.objects.create(org=acme, name="Reports editing")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=reports, can_edit=ALLOW)
    task = TaskNode.objects.create(graph=flow, node_name="summarize")
    task.surface_list.set([surface])
    inline_surface = InlineSurface.objects.create(task_node=task)
    version = _save(flow)
    InlineSurfaceStorageItem.objects.create(
        inline_surface=inline_surface, storage_file=final, can_edit=DENY
    )

    with pytest.raises(MachineFileAccessDeniedError):
        _restore(version, viewer)

    assert _inline_rows(TaskNode.objects.get(graph=flow)) == [
        ("reports/final/", UNSET, UNSET, DENY, UNSET)
    ]


def _queries_of_restoring_file_access(acme, user, node_count):
    """Queries the version file access code issues for a flow of `node_count` python nodes."""
    graph = Graph.objects.create(name=f"{node_count}-nodes", org=acme)
    StartNode.objects.create(graph=graph, variables={})
    files = store(acme, *(f"nodes-{node_count}/{index}.csv" for index in range(node_count)))
    for storage_file in files:
        _python_node(graph, (storage_file, {"can_view": ALLOW}))
    version = _save(graph)
    service = GraphVersioningService()
    prepared = service._prepare(version)
    nodes = prepared.filtered_snapshot["nodes"]
    with CaptureQueriesContext(connection) as checking:
        file_access = _VersionFileAccess.of(nodes, acme.id)
        file_access.assert_restore_allowed(_ceiling_for_user(user, acme.id), graph)
        file_access.keep_held(_FileAccessCopy.for_user(user, acme.id))
    node_mapper = service._manager.apply_snapshot_to_graph(
        graph, prepared.filtered_snapshot, prepared.available_dependencies
    )
    with CaptureQueriesContext(connection) as writing:
        file_access.write(node_mapper)
    assert PythonNode.objects.filter(graph=graph, storage_access_list__isnull=False).count() == (
        node_count
    )
    return len(checking), len(writing)


@pytest.mark.django_db
def test_version_file_access_queries_do_not_grow_with_the_nodes(acme, editor):
    one = _queries_of_restoring_file_access(acme, editor, 1)
    ten = _queries_of_restoring_file_access(acme, editor, 10)

    assert one == ten


@pytest.mark.django_db
def test_restore_with_rows_the_restorer_may_view_passes_for_a_viewer(flow, viewer, report):
    _python_node(flow, (report, {"can_list": ALLOW, "can_view": ALLOW, "can_edit": DENY}))
    version = _save(flow)
    NodeStorageAccessItem.objects.all().delete()

    _restore(version, viewer)

    assert _rows(PythonNode.objects.get(graph=flow).storage_access_list) == [
        ("report.csv", ALLOW, ALLOW, DENY, UNSET)
    ]


def _bin(storage_file):
    StorageFile.all_objects.filter(pk=storage_file.pk).update(
        active=False, soft_deleted_at=timezone.now()
    )


def _remove_for_good(storage_file):
    StorageFile.all_objects.filter(pk=storage_file.pk).delete()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("remove", "path", "message"),
    [
        pytest.param(
            _bin,
            "report.csv",
            "Dropped view on 'report.csv' in 'code' — the file no longer exists",
            id="binned-file-named-by-its-path",
        ),
        pytest.param(
            _remove_for_good,
            "",
            "Dropped view on a deleted file in 'code'",
            id="file-gone-for-good",
        ),
    ],
)
def test_restored_row_of_a_deleted_file_is_skipped_with_a_warning(
    flow, editor, report, notes, remove, path, message
):
    _python_node(
        flow,
        (report, {"can_view": ALLOW, "can_edit": DENY}),
        (notes, {"can_view": ALLOW}),
    )
    version = _save(flow)
    remove(report)

    result = _restore(version, editor)

    restored = PythonNode.objects.get(graph=flow)
    assert _rows(restored.storage_access_list) == [("notes.txt", UNSET, ALLOW, UNSET, UNSET)]
    assert [w for w in result["warnings"] if w["type"] == "file_access_dropped"] == [
        {
            "type": "file_access_dropped",
            "path": path,
            "source": "code",
            "actions": ["view"],
            "message": message,
        }
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("still_attached", "refused"),
    [
        pytest.param(False, True, id="attached-anew-is-refused"),
        pytest.param(True, False, id="already-held-by-the-flow-passes"),
    ],
)
def test_restore_reattaching_a_surface_counts_only_rows_the_flow_does_not_hold(
    acme, flow, viewer, report, still_attached, refused
):
    surface = Surface.objects.create(org=acme, name="Report editing")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=report, can_edit=ALLOW)
    task = TaskNode.objects.create(graph=flow, node_name="summarize")
    task.surface_list.set([surface])
    version = _save(flow)
    if not still_attached:
        task.surface_list.clear()

    if refused:
        with pytest.raises(MachineFileAccessDeniedError):
            _restore(version, viewer)
        assert list(TaskNode.objects.get(graph=flow).surface_list.all()) == []
    else:
        _restore(version, viewer)
        assert list(TaskNode.objects.get(graph=flow).surface_list.all()) == [surface]


@pytest.mark.django_db
def test_restore_giving_another_node_a_surface_the_flow_gives_one_node_is_refused(
    acme, flow, viewer, report
):
    surface = Surface.objects.create(org=acme, name="Report editing")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=report, can_edit=ALLOW)
    holder = TaskNode.objects.create(graph=flow, node_name="holder")
    holder.surface_list.set([surface])
    other = TaskNode.objects.create(graph=flow, node_name="other")
    other.surface_list.set([surface])
    version = _save(flow)
    other.surface_list.clear()

    with pytest.raises(MachineFileAccessDeniedError):
        _restore(version, viewer)

    assert {
        node.node_name: list(node.surface_list.all()) for node in TaskNode.objects.filter(graph=flow)
    } == {"holder": [surface], "other": []}


@pytest.mark.django_db
def test_plain_export_contains_no_file_list(flow, report):
    _python_node(flow, (report, {"can_view": ALLOW}))
    task = TaskNode.objects.create(graph=flow, node_name="summarize")
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=task),
        storage_file=report,
        can_view=ALLOW,
    )

    data = (
        ExportService(entity_registry)
        .export_entities(EntityType.GRAPH, [flow.id], policy=UNRESTRICTED_EXPORT_POLICY)
        .data
    )

    (exported_flow,) = data[EntityType.GRAPH]
    nodes = {node["node_type"]: node for node in exported_flow["nodes"]}
    assert "storage_access_list" not in nodes["PythonNode"]
    assert "storage_items" not in nodes["TaskNode"]["inline_surface"]


@pytest.mark.django_db
def test_create_graph_from_version_caps_rows_and_reports_them(acme, flow, viewer, report):
    _python_node(flow, (report, {"can_view": ALLOW, "can_edit": ALLOW, "can_delete": DENY}))
    version = _save(flow)

    response = client_of(viewer, acme).post(f"/api/graph-versions/{version.pk}/create-graph/")

    assert response.status_code == status.HTTP_201_CREATED, response.data
    new_node = PythonNode.objects.get(graph_id=response.data["graph_id"])
    assert _rows(new_node.storage_access_list) == [("report.csv", UNSET, ALLOW, UNSET, DENY)]
    assert [w for w in response.data["warnings"] if w["type"] == "file_access_dropped"] == [
        {
            "type": "file_access_dropped",
            "path": "report.csv",
            "source": "code",
            "actions": ["edit"],
            "message": "Dropped edit on 'report.csv' in 'code' — you do not hold it",
        }
    ]


@pytest.mark.django_db
def test_create_graph_from_version_attaching_a_surface_the_creator_cannot_hand_out_is_refused(
    acme, flow, viewer, report
):
    surface = Surface.objects.create(org=acme, name="Report editing")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=report, can_edit=ALLOW)
    TaskNode.objects.create(graph=flow, node_name="summarize").surface_list.set([surface])
    version = _save(flow)
    flows_before = Graph.objects.count()

    response = client_of(viewer, acme).post(f"/api/graph-versions/{version.pk}/create-graph/")

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.data
    assert Graph.objects.count() == flows_before
