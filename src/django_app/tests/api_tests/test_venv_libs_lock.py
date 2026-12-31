"""The libraries of a venv are locked by the file access of the code that runs in it (ADR-0008).

Code in a venv runs with its libraries, so changing them changes what code run with
file access executes: the caller must hold every file action of the rows that code runs
with. `libs_lock` tells them why they may not; a rename needs nothing. A venv still to be
built takes whatever versions of a custom library exist, so adding or deleting one is locked
the same way. The sandbox is the external boundary and the only thing replaced.
"""

from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework import status

from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, GraphStorageFilePermission, PythonCode
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    PythonNode,
    WebhookTriggerNode,
)
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tests.entity_permission_fixtures import store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.sandbox_fake import patched_sandbox

CLIENT_PATH = "proxies.sandbox.services.VenvService.client_class"

ALL_PERMISSIONS = (
    Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE | Permission.LIST
)

LOCKED = (
    "Code that runs in this virtual environment has file access you don't have. "
    "You can rename it, but not change its libraries."
)


@pytest.fixture
def sandbox_client():
    with patch(CLIENT_PATH) as client_class:
        yield client_class.return_value.__enter__.return_value


@pytest.fixture
def flow(acme):
    return Graph.objects.create(name="venv-lock-flow", org=acme)


@pytest.fixture
def report(acme):
    return store(acme, "report.csv")[0]


@pytest.fixture
def summary(acme):
    return store(acme, "summary.csv")[0]


@pytest.fixture
def no_delete_user(custom_role_user, acme):
    """Full access to venvs, and Files except Delete."""
    return custom_role_user(
        acme,
        "venv-lock-no-delete@example.com",
        {
            ResourceType.VENVS: ALL_PERMISSIONS,
            ResourceType.FILES: Permission.READ | Permission.CREATE | Permission.UPDATE,
        },
    )


@pytest.fixture
def full_files_user(custom_role_user, acme):
    """Full access to venvs and every Files permission."""
    return custom_role_user(
        acme,
        "venv-lock-full-files@example.com",
        {
            ResourceType.VENVS: ALL_PERMISSIONS,
            ResourceType.FILES: ALL_PERMISSIONS,
        },
    )


def _venv(org, resource_id):
    return SandboxVenvBinding.objects.create(org_id=org.id, resource_id=str(resource_id))


def _upstream_venv(binding, libs=()):
    return {
        "id": int(binding.resource_id),
        "name": f"venv-{binding.resource_id}",
        "libs": list(libs),
        "status": "completed",
        "error": None,
    }


def _upstream(*bindings):
    result = [_upstream_venv(binding) for binding in bindings]
    return {
        "count": len(result),
        "limit": 0,
        "offset": 0,
        "next": None,
        "previous": None,
        "result": result,
    }


def _python_code(venv):
    return PythonCode.objects.create(code="def main(): return 1", entrypoint="main", venv=venv)


def _picking(node, storage_file, permissions, pick_field="graph_storage_file_permissions"):
    """`node` picks a new row of its flow's Flow files on `storage_file` with `permissions`."""
    row = GraphStorageFilePermission.objects.create(
        graph=node.graph, storage_file=storage_file, permissions=int(permissions)
    )
    getattr(node, pick_field).add(row)
    return node


def _run_python_node_in(flow, venv, storage_file, permissions, *, name="py"):
    node = PythonNode.objects.create(graph=flow, node_name=name, python_code=_python_code(venv))
    return _picking(node, storage_file, permissions)


def _client(client_as, user, org):
    client = client_as(user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def locked_and_free(acme, flow, report, summary):
    locked = _venv(acme, 7001)
    free = _venv(acme, 7002)
    _run_python_node_in(flow, locked, report, Permission.DELETE)
    _run_python_node_in(flow, free, summary, Permission.READ, name="py-view-only")
    return locked, free


@pytest.mark.django_db
def test_list_marks_the_locked_venv_and_leaves_the_other_null(
    client_as, no_delete_user, acme, locked_and_free, sandbox_client
):
    locked, free = locked_and_free
    sandbox_client.list.return_value = _upstream(locked, free)

    response = _client(client_as, no_delete_user, acme).get("/api/venvs/")

    assert response.status_code == status.HTTP_200_OK
    locks = {item["id"]: item["libs_lock"] for item in response.data["result"]}
    assert locks == {locked.pk: LOCKED, free.pk: None}


@pytest.mark.django_db
def test_retrieve_carries_the_lock(client_as, no_delete_user, acme, locked_and_free, sandbox_client):
    locked, _ = locked_and_free
    sandbox_client.retrieve.return_value = _upstream_venv(locked)

    response = _client(client_as, no_delete_user, acme).get(f"/api/venvs/{locked.pk}/")

    assert response.data["libs_lock"] == LOCKED


@pytest.mark.django_db
@pytest.mark.parametrize("holder", ["full_files_user", "superadmin"])
def test_a_caller_holding_the_actions_gets_null(
    holder, request, client_as, acme, locked_and_free, sandbox_client
):
    locked, _ = locked_and_free
    sandbox_client.retrieve.return_value = _upstream_venv(locked)

    response = _client(client_as, request.getfixturevalue(holder), acme).get(
        f"/api/venvs/{locked.pk}/"
    )

    assert response.data["libs_lock"] is None


@pytest.mark.django_db
def test_rows_of_every_code_slot_in_the_venv_are_combined(
    client_as, no_delete_user, acme, flow, report, summary, sandbox_client
):
    venv = _venv(acme, 7201)
    # Webhook code may edit, which the caller holds; the classification table's post slot
    # may delete, which they lack.
    _picking(
        WebhookTriggerNode.objects.create(
            graph=flow, node_name="hook", python_code=_python_code(venv)
        ),
        report,
        Permission.UPDATE,
    )
    _picking(
        ClassificationDecisionTableNode.objects.create(
            graph=flow, node_name="cdt", post_python_code=_python_code(venv)
        ),
        summary,
        Permission.DELETE,
        "post_graph_storage_file_permissions",
    )
    sandbox_client.retrieve.return_value = _upstream_venv(venv)

    response = _client(client_as, no_delete_user, acme).get(f"/api/venvs/{venv.pk}/")

    assert response.data["libs_lock"] == LOCKED


@pytest.mark.django_db
def test_a_slot_locks_only_the_venv_its_own_code_runs_in(
    client_as, no_delete_user, acme, flow, report, sandbox_client
):
    venv = _venv(acme, 7202)
    _picking(
        ClassificationDecisionTableNode.objects.create(
            graph=flow,
            node_name="cdt",
            pre_python_code=PythonCode.objects.create(code="x"),
            post_python_code=_python_code(venv),
        ),
        report,
        Permission.DELETE,
        "pre_graph_storage_file_permissions",
    )
    sandbox_client.retrieve.return_value = _upstream_venv(venv)

    response = _client(client_as, no_delete_user, acme).get(f"/api/venvs/{venv.pk}/")

    assert response.data["libs_lock"] is None


@pytest.mark.django_db
def test_code_of_a_node_in_the_recycle_bin_still_locks_the_venv(
    client_as, no_delete_user, acme, flow, report, sandbox_client
):
    # Restoring the node would run its code with the new libraries and its rows again.
    venv = _venv(acme, 7203)
    node = _run_python_node_in(flow, venv, report, Permission.DELETE)
    PythonNode.all_objects.filter(pk=node.pk).update(active=False, soft_deleted_at=timezone.now())
    sandbox_client.retrieve.return_value = _upstream_venv(venv)

    response = _client(client_as, no_delete_user, acme).get(f"/api/venvs/{venv.pk}/")

    assert response.data["libs_lock"] == LOCKED


@pytest.mark.django_db
def test_code_in_another_org_does_not_lock_the_venv(
    client_as, no_delete_user, acme, beta, sandbox_client
):
    venv = _venv(acme, 7301)
    foreign_flow = Graph.objects.create(name="foreign", org=beta)
    _run_python_node_in(foreign_flow, venv, store(beta, "foreign.csv")[0], Permission.DELETE)
    sandbox_client.retrieve.return_value = _upstream_venv(venv)

    response = _client(client_as, no_delete_user, acme).get(f"/api/venvs/{venv.pk}/")

    assert response.data["libs_lock"] is None


@pytest.mark.django_db
def test_a_rename_succeeds_and_the_answer_still_reports_the_lock(
    client_as, no_delete_user, acme, locked_and_free, sandbox_client
):
    locked, _ = locked_and_free
    current = _upstream_venv(locked)
    sandbox_client.retrieve.return_value = current
    sandbox_client.update.return_value = {**current, "name": "renamed"}

    response = _client(client_as, no_delete_user, acme).patch(
        f"/api/venvs/{locked.pk}/", {"name": "renamed"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.data["name"] == "renamed"
    assert response.data["libs_lock"] == LOCKED


REQUESTS = {"name": "requests", "version": "2.32.3"}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stored", "libs"),
    [
        ([], [REQUESTS]),
        # Where a library comes from is part of what it installs; the public one needs no upload.
        ([{**REQUESTS, "is_custom": True}], [{**REQUESTS, "is_custom": False}]),
    ],
    ids=["add a library", "flip is_custom"],
)
def test_changing_the_libraries_needs_every_file_action_of_the_code(
    stored, libs, client_as, no_delete_user, full_files_user, acme, locked_and_free, sandbox_client
):
    locked, _ = locked_and_free
    sandbox_client.retrieve.return_value = _upstream_venv(locked, stored)
    sandbox_client.update.return_value = _upstream_venv(locked, libs)
    url = f"/api/venvs/{locked.pk}/"

    refused = _client(client_as, no_delete_user, acme).patch(url, {"libs": libs}, format="json")
    allowed = _client(client_as, full_files_user, acme).patch(url, {"libs": libs}, format="json")

    assert refused.status_code == status.HTTP_403_FORBIDDEN, refused.content
    assert refused.data["errors"][0]["detail"] == LOCKED
    assert allowed.status_code == status.HTTP_200_OK, allowed.content
    assert sandbox_client.update.call_count == 1


# ---- the versions of a custom library ----

LIBRARY_LOCKED = (
    "Code that runs in a virtual environment still to install this library has file "
    "access you don't have. You can't add or delete its versions."
)
# A venv not built yet names the library by a range; its build stamps the version it took.
TAKES_ANY_VERSION = {"name": "Acme_Parser", "specification": ">=1.0", "is_custom": True}


@pytest.fixture
def library_client():
    with patch("proxies.sandbox.services.CustomLibraryService.client_class") as client_class:
        client = client_class.return_value.__enter__.return_value
        client.retrieve.return_value = {"id": 9001, "name": "acme-parser"}
        client.upload_wheel.return_value = {"id": 5, "version": "1.3.0"}
        yield client


def _library_user(custom_role_user, acme, email, files):
    return custom_role_user(
        acme,
        email,
        {ResourceType.CUSTOM_LIBRARIES: ALL_PERMISSIONS, ResourceType.FILES: files},
    )


def _change_a_version(client, library, method):
    url = f"/api/custom-libraries/{library.pk}/wheels/"
    if method == "upload":
        wheel = SimpleUploadedFile("acme_parser-1.3.0-py3-none-any.whl", b"PK\x03\x04zip")
        return client.post(url, {"file": wheel}, format="multipart")
    return client.delete(f"{url}5/")


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["upload", "delete"])
@pytest.mark.parametrize(
    ("entry", "library_name_known", "locked"),
    [
        (TAKES_ANY_VERSION, True, True),
        ({**TAKES_ANY_VERSION, "version": "1.2.0"}, True, False),
        ({**TAKES_ANY_VERSION, "name": "other-parser"}, True, False),
        ({**TAKES_ANY_VERSION, "is_custom": False}, True, False),
        # Fail closed: a library the sandbox cannot name could be any unversioned custom entry.
        ({**TAKES_ANY_VERSION, "name": "other-parser"}, False, True),
        # Fail closed: an entry that cannot be read could name this library at any version.
        ("acme-parser", True, True),
    ],
    ids=[
        "unbuilt venv takes any version",
        "built venv",
        "another library",
        "index package",
        "library name unknown",
        "unreadable entry",
    ],
)
def test_a_new_or_deleted_version_needs_every_file_action_of_code_in_a_venv_still_to_take_one(
    method, entry, library_name_known, locked, client_as, custom_role_user, acme,
    locked_and_free, sandbox_client, library_client,
):
    venv, _ = locked_and_free
    if not library_name_known:
        library_client.retrieve.side_effect = ConnectionError("sandbox unreachable")
    sandbox_client.list.side_effect = lambda **kwargs: {
        **_upstream(venv),
        "result": [_upstream_venv(venv, [entry])],
    }
    library = SandboxCustomLibraryBinding.objects.create(org_id=acme.id, resource_id="9001")
    no_delete = _library_user(
        custom_role_user, acme, "library-no-delete@example.com",
        Permission.READ | Permission.CREATE | Permission.UPDATE,
    )
    full_files = _library_user(custom_role_user, acme, "library-full@example.com", ALL_PERMISSIONS)
    succeeded = status.HTTP_201_CREATED if method == "upload" else status.HTTP_204_NO_CONTENT

    response = _change_a_version(_client(client_as, no_delete, acme), library, method)

    if locked:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert response.data["errors"][0]["detail"] == LIBRARY_LOCKED
        assert not library_client.upload_wheel.called and not library_client.remove_wheel.called
        response = _change_a_version(_client(client_as, full_files, acme), library, method)
    assert response.status_code == succeeded, response.content


# ---- a venv in the recycle bin ----

BUILT_LIBRARY = {"name": "acme-parser", "specification": "", "version": "1.2.0", "is_custom": True}


@pytest.fixture
def sandbox():
    with patched_sandbox() as fake:
        fake.library_client.upload_wheel.return_value = {"id": 5, "version": "1.3.0"}
        yield fake


@pytest.fixture
def binned_venv(client_as, superadmin, acme, flow, report, sandbox):
    """Factory: a venv in the bin whose code, of a flow in the bin, may delete the report."""

    def _make(libs, *, build_status="completed"):
        venv = sandbox.add_venv(acme, "data", libs=libs, status=build_status)
        _run_python_node_in(flow, venv, report, Permission.DELETE)
        move_to_recycle_bin(flow, None)
        deleted = _client(client_as, superadmin, acme).delete(f"/api/venvs/{venv.pk}/")
        assert deleted.status_code == status.HTTP_204_NO_CONTENT, deleted.content
        sandbox.updates.clear()
        return venv

    return _make


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("change", "succeeded"), [("upload", 201), ("delete", 204), ("delete the library", 204)]
)
def test_a_built_venv_in_the_bin_locks_the_versions_of_a_library_it_names(
    change, succeeded, client_as, custom_role_user, acme, sandbox, binned_venv
):
    """Restoring the venv can build it anew, from the version stored by then."""
    library = sandbox.add_library(acme, "acme-parser")
    binned_venv([BUILT_LIBRARY])
    no_delete = _library_user(
        custom_role_user, acme, "library-no-delete@example.com",
        Permission.READ | Permission.CREATE | Permission.UPDATE,
    )
    full_files = _library_user(custom_role_user, acme, "library-full@example.com", ALL_PERMISSIONS)

    def send_as(user):
        client = _client(client_as, user, acme)
        if change == "delete the library":
            return client.delete(f"/api/custom-libraries/{library.pk}/")
        return _change_a_version(client, library, change)

    refused = send_as(no_delete)
    library_client = sandbox.library_client
    changed_by_the_refused = (
        library_client.upload_wheel.called
        or library_client.remove_wheel.called
        or bool(sandbox.removed)
    )
    allowed = send_as(full_files)

    assert refused.status_code == status.HTTP_403_FORBIDDEN, refused.content
    assert not changed_by_the_refused
    assert allowed.status_code == succeeded, allowed.content


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("custom_library_exists", "build_status", "refused"),
    [
        pytest.param(False, "completed", True, id="custom-library-missing"),
        pytest.param(True, "waiting", True, id="never-finished-building"),
        pytest.param(True, "completed", False, id="built-and-nothing-missing"),
    ],
)
def test_restoring_a_venv_that_is_built_anew_needs_every_file_action_of_its_code(
    custom_library_exists, build_status, refused, client_as, no_delete_user, full_files_user,
    acme, sandbox, binned_venv,
):
    if custom_library_exists:
        sandbox.add_library(acme, "acme-parser")
    venv = binned_venv([BUILT_LIBRARY, REQUESTS], build_status=build_status)
    url = f"/api/venvs/{venv.pk}/restore/"

    response = _client(client_as, no_delete_user, acme).post(url)

    if refused:
        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert SandboxVenvBinding.deleted_objects.filter(pk=venv.pk).exists()
        assert sandbox.updates == []
        response = _client(client_as, full_files_user, acme).post(url)
    assert response.status_code == status.HTTP_200_OK, response.content
    assert SandboxVenvBinding.objects.filter(pk=venv.pk).exists()
