"""The libraries of a venv are locked by the file access of the code that runs in it (spec 8.2).

Code in a venv runs with its libraries, so changing them changes what code run with
file access executes: the caller must hold every file action of the rows that code runs
with. `libs_lock` tells them why they may not; a rename needs nothing. A venv still to be
built takes whatever versions of a custom library exist, so adding or deleting one is locked
the same way. The sandbox is the external boundary and the only thing replaced.
"""

from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework import status

from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, PythonCode
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    PythonNode,
    WebhookTriggerNode,
)
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tests.entity_permission_fixtures import store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

CLIENT_PATH = "proxies.sandbox.services.VenvService.client_class"

ALL_PERMISSIONS = (
    Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE | Permission.LIST
)

LOCKED = (
    "Code that runs in this virtual environment has file access you don't have. "
    "You can rename it, but not change its libraries."
)
DELETE_ROW = {"can_delete": "allow"}
EDIT_ROW = {"can_edit": "allow"}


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


def _access_list(storage_file, flags):
    access_list = NodeStorageAccessList.objects.create()
    NodeStorageAccessItem.objects.create(
        access_list=access_list, storage_file=storage_file, **flags
    )
    return access_list


def _run_python_node_in(flow, venv, storage_file, flags, *, name="py"):
    return PythonNode.objects.create(
        graph=flow,
        node_name=name,
        python_code=_python_code(venv),
        storage_access_list=_access_list(storage_file, flags),
    )


def _client(client_as, user, org):
    client = client_as(user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def locked_and_free(acme, flow, report):
    locked = _venv(acme, 7001)
    free = _venv(acme, 7002)
    _run_python_node_in(flow, locked, report, DELETE_ROW)
    _run_python_node_in(flow, free, report, {"can_delete": "deny"}, name="py-denied")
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
def test_list_reads_the_locks_in_a_bounded_number_of_queries(
    client_as, no_delete_user, acme, flow, report, sandbox_client
):
    first = _venv(acme, 7101)
    _run_python_node_in(flow, first, report, DELETE_ROW, name="py-1")
    listed = [first]
    # The gateway takes `result` off the page it is given, so every call needs a fresh one.
    sandbox_client.list.side_effect = lambda **kwargs: _upstream(*listed)
    client = _client(client_as, no_delete_user, acme)
    with CaptureQueriesContext(connection) as one_venv:
        one = client.get("/api/venvs/")

    more = [_venv(acme, 7102 + offset) for offset in range(5)]
    for offset, venv in enumerate(more):
        _run_python_node_in(flow, venv, report, DELETE_ROW, name=f"py-{offset + 2}")
    listed.extend(more)
    with CaptureQueriesContext(connection) as six_venvs:
        six = client.get("/api/venvs/")

    assert [item["libs_lock"] for item in one.data["result"]] == [LOCKED]
    assert [item["libs_lock"] for item in six.data["result"]] == [LOCKED] * 6
    assert len(six_venvs) == len(one_venv)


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
    client_as, no_delete_user, acme, flow, report, sandbox_client
):
    venv = _venv(acme, 7201)
    # Webhook code may edit, which the caller holds; the classification table's post slot
    # may delete, which they lack.
    WebhookTriggerNode.objects.create(
        graph=flow,
        node_name="hook",
        python_code=_python_code(venv),
        storage_access_list=_access_list(report, EDIT_ROW),
    )
    ClassificationDecisionTableNode.objects.create(
        graph=flow,
        node_name="cdt",
        post_python_code=_python_code(venv),
        post_storage_access_list=_access_list(report, DELETE_ROW),
    )
    sandbox_client.retrieve.return_value = _upstream_venv(venv)

    response = _client(client_as, no_delete_user, acme).get(f"/api/venvs/{venv.pk}/")

    assert response.data["libs_lock"] == LOCKED


@pytest.mark.django_db
def test_a_slot_locks_only_the_venv_its_own_code_runs_in(
    client_as, no_delete_user, acme, flow, report, sandbox_client
):
    venv = _venv(acme, 7202)
    ClassificationDecisionTableNode.objects.create(
        graph=flow,
        node_name="cdt",
        pre_python_code=PythonCode.objects.create(code="x"),
        post_python_code=_python_code(venv),
        pre_storage_access_list=_access_list(report, DELETE_ROW),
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
    node = _run_python_node_in(flow, venv, report, DELETE_ROW)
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
    _run_python_node_in(foreign_flow, venv, store(beta, "foreign.csv")[0], DELETE_ROW)
    sandbox_client.retrieve.return_value = _upstream_venv(venv)

    response = _client(client_as, no_delete_user, acme).get(f"/api/venvs/{venv.pk}/")

    assert response.data["libs_lock"] is None


@pytest.mark.django_db
def test_create_answers_with_a_null_lock(client_as, no_delete_user, acme, sandbox_client):
    sandbox_client.create.return_value = {
        "id": 7401,
        "name": "fresh",
        "libs": [],
        "status": "declared",
        "error": None,
    }

    response = _client(client_as, no_delete_user, acme).post(
        "/api/venvs/", {"name": "fresh", "libs": []}, format="json"
    )

    assert response.status_code == status.HTTP_201_CREATED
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
    assert refused.data["message"] == LOCKED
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
        assert response.data["message"] == LIBRARY_LOCKED
        assert not library_client.upload_wheel.called and not library_client.remove_wheel.called
        response = _change_a_version(_client(client_as, full_files, acme), library, method)
    assert response.status_code == succeeded, response.content
