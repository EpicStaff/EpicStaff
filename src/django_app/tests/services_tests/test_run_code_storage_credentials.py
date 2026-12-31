"""Temporary storage credentials for a bare test run (/run-python-code/).

A test run of a python tool's code gets its own service account, scoped to
`test-runs/<execution id>/` under the org's prefix, handed to the sandbox on the
submission and revoked when the result comes back. The storage backend's admin
API is the external boundary, replaced by FakeStorageGateway.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from pydantic import BaseModel, ValidationError

from agents.models import Surface
from agents.models.surface_models import SurfacePythonTool, SurfaceStorageItem, ToolMode
from rbac.models import Organization
from rbac.models.enums import Permission
from src.shared.models import CodeResultData
from storage_credentials.exceptions import OrgStorageCredentialMissingError
from storage_credentials.models import TemporaryStorageAccount
from tables.models import (
    Graph,
    GraphStorageFilePermission,
    PythonCode,
    PythonCodeResult,
    PythonNode,
    StorageFile,
)
from tables.services.redis_pubsub import RedisPubSub
from tables.services.run_python_code_service import RunPythonCodeService
from tools.models import PythonCodeTool

GATEWAY_PATH = "storage_credentials.services.session_credential_service.StorageAdminGateway"
ORG_CREDENTIALS_PATH = "storage_credentials.services.session_credential_service.org_credential_store.get"


class FakeStorageGateway:
    """Records the service accounts minted and deleted in the storage backend."""

    def __init__(self, delete_error: Exception | None = None):
        self.created: list[dict] = []
        self.deleted: list[str] = []
        self.delete_error = delete_error

    def __call__(self, *args, **kwargs):
        return self

    async def create_service_account(self, **kwargs):
        self.created.append(kwargs)
        return f"temp-access-{len(self.created)}", f"temp-secret-{len(self.created)}"

    async def delete_service_account(self, access_key):
        if self.delete_error is not None:
            raise self.delete_error
        self.deleted.append(access_key)

    async def close(self):
        pass


@pytest.fixture
def gateway():
    fake = FakeStorageGateway()
    with (
        patch(GATEWAY_PATH, fake),
        patch(ORG_CREDENTIALS_PATH, return_value=SimpleNamespace(access_key="org-access", secret_key="org-secret")),
    ):
        yield fake


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org TestRunStorage")


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(email="testrun@example.com", password="StrongPass123!")


@pytest.fixture
def python_code(db):
    return PythonCode.objects.create(code="def main(**kw): return kw", entrypoint="main", global_kwargs={})


def _run(python_code, org, user, sandbox_intake) -> tuple[str, list[dict]]:
    """Start a test run; returns its execution id and the bodies it submitted."""
    execution_id = RunPythonCodeService().run_code(
        python_code_id=python_code.pk, varaibles={}, organization_id=org.id, user=user
    )
    return execution_id, sandbox_intake.bodies


def _temporary_accounts(execution_id):
    return TemporaryStorageAccount.objects.filter(python_code_result__execution_id=execution_id)


@pytest.mark.django_db
@pytest.mark.parametrize("built_in", [False, True], ids=["org-tool", "built-in-tool"])
def test_a_tool_run_reaches_only_its_own_scratch_folder(
    gateway, org, user, python_code, sandbox_intake, built_in
):
    """The files a surface grants the tool are out of reach too: a test run has no surface."""
    tool = PythonCodeTool.objects.create(
        python_code=python_code, org_id=None if built_in else org.id, built_in=built_in
    )
    surface = Surface.objects.create(org=org, name="granting-surface", instructions="")
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ToolMode.ALLOW)
    granted = StorageFile.objects.create(org=org, name="report.txt", path="reports/report.txt")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=granted, can_view="allow")

    execution_id, submitted = _run(python_code, org, user, sandbox_intake)

    (task,) = submitted
    assert (task["use_storage"], task["storage_allowed_paths"], task["storage_org_prefix"]) == (
        True,
        [f"test-runs/{execution_id}/"],
        f"org_{org.id}",
    )
    assert task["storage_credentials"] == {
        "access_key": "temp-access-1",
        "secret_key": "temp-secret-1",
        "shared_actions": [],
        "own_paths": [f"test-runs/{execution_id}/"],
    }
    assert list(_temporary_accounts(execution_id).values_list("access_key", flat=True)) == ["temp-access-1"]
    (minted,) = gateway.created
    assert f"/org_{org.id}/test-runs/{execution_id}/*" in json.dumps(minted["policy"])
    assert "report.txt" not in json.dumps(minted["policy"])


@pytest.mark.django_db
@pytest.mark.parametrize("tool_org", [None, "other"], ids=["not-a-tool", "tool-in-another-org"])
def test_run_of_code_that_is_no_tool_of_the_org_mints_nothing(
    gateway, org, user, python_code, tool_org, sandbox_intake
):
    """Storage is resolved per org: another org's tool for the same code doesn't count."""
    if tool_org:
        other_org = Organization.objects.create(name="Org Other")
        PythonCodeTool.objects.create(python_code=python_code, org_id=other_org.id)

    execution_id, submitted = _run(python_code, org, user, sandbox_intake)

    (task,) = submitted
    assert (task["use_storage"], task["storage_credentials"]) == (False, None)
    assert gateway.created == []
    assert not _temporary_accounts(execution_id).exists()
    assert PythonCodeResult.objects.filter(execution_id=execution_id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "storage_failure",
    [
        lambda gateway: patch(ORG_CREDENTIALS_PATH, side_effect=OrgStorageCredentialMissingError()),
        lambda gateway: patch.object(
            gateway, "create_service_account", AsyncMock(side_effect=ConnectionError("storage is down"))
        ),
    ],
    ids=["org-has-no-storage", "storage-server-down"],
)
def test_a_tool_runs_without_storage_when_its_credentials_cannot_be_issued(
    gateway, org, user, python_code, sandbox_intake, storage_failure
):
    """Most tools never touch a file, so missing storage must not stop their test run."""
    PythonCodeTool.objects.create(python_code=python_code, org_id=org.id)

    with storage_failure(gateway):
        execution_id, submitted = _run(python_code, org, user, sandbox_intake)

    (task,) = submitted
    assert task["code"] == "def main(**kw): return kw"
    assert (
        task["use_storage"],
        task["storage_credentials"],
        task["storage_org_prefix"],
        task["storage_allowed_paths"],
    ) == (False, None, None, [])
    assert PythonCodeResult.objects.get(execution_id=execution_id).status == PythonCodeResult.Status.PENDING


def _validation_error() -> ValidationError:
    class Probe(BaseModel):
        value: int

    try:
        Probe(value="not-an-int")
    except ValidationError as error:
        return error
    raise AssertionError("expected a ValidationError")


@pytest.mark.django_db
def test_task_that_cannot_be_built_revokes_the_credentials_it_minted(
    gateway, org, user, python_code, sandbox_intake
):
    """Nothing is submitted, so no result will ever come back to revoke them."""
    PythonCodeTool.objects.create(python_code=python_code, org_id=org.id)

    with patch("tables.services.run_python_code_service.CodeTaskData", side_effect=_validation_error()):
        execution_id, submitted = _run(python_code, org, user, sandbox_intake)

    assert submitted == []
    assert PythonCodeResult.objects.get(execution_id=execution_id).status == PythonCodeResult.Status.ERROR
    assert gateway.deleted == ["temp-access-1"]
    assert not _temporary_accounts(execution_id).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("status_code", "transport_error"),
    [
        (500, None),
        (503, None),
        # An unreachable sandbox must fail the run here rather than escape the view and
        # strand the row as PENDING.
        (None, httpx.ConnectError("connection refused")),
    ],
    ids=["refused", "full", "unreachable"],
)
def test_a_submission_the_sandbox_does_not_take_revokes_the_credentials_it_minted(
    gateway, org, user, python_code, sandbox_intake, status_code, transport_error
):
    """No result will come back to revoke them, so the failed submission does."""
    PythonCodeTool.objects.create(python_code=python_code, org_id=org.id)
    if status_code is not None:
        sandbox_intake.status_code = status_code
    sandbox_intake.transport_error = transport_error

    execution_id, _ = _run(python_code, org, user, sandbox_intake)

    assert PythonCodeResult.objects.get(execution_id=execution_id).status == PythonCodeResult.Status.ERROR
    assert gateway.deleted == ["temp-access-1"]
    assert not _temporary_accounts(execution_id).exists()


@pytest.mark.django_db
def test_a_refused_storage_scope_tells_the_user_why_in_stderr(
    gateway, org, user, python_code, sandbox_intake
):
    graph = Graph.objects.create(name="wildcard-folder-flow", org=org)
    folder = StorageFile.objects.create(org=org, name="*", path="*/", item_type="folder")
    row = GraphStorageFilePermission.objects.create(
        graph=graph, storage_file=folder, permissions=int(Permission.READ)
    )
    node = PythonNode.objects.create(graph=graph, python_code=python_code)
    node.graph_storage_file_permissions.add(row)

    execution_id = RunPythonCodeService().run_target(
        target_type="python_node", target_id=node.pk, variables={}, organization_id=org.id, user=user
    )

    result = PythonCodeResult.objects.get(execution_id=execution_id)
    assert result.status == PythonCodeResult.Status.ERROR
    assert "'*/'" in result.stderr  # names the folder the user must rename
    assert sandbox_intake.bodies == []
    assert gateway.created == []


def _deliver_result(execution_id: str) -> None:
    handler = RedisPubSub()
    handler.redis_client = None
    message = CodeResultData(execution_id=execution_id, result_data="ok", stderr="", stdout="", returncode=0)
    # The handler normally runs in its own thread with its own connection.
    with patch("tables.services.redis_pubsub.close_old_connections"):
        handler.code_results_handler({"data": message.model_dump_json()})


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("access_key", "delete_error", "revoked", "row_left"),
    [
        ("temp-key", None, ["temp-key"], False),
        # The manager's backstop sweep retries a revocation that failed here.
        ("temp-key", RuntimeError("gateway error"), [], True),
        (None, None, [], False),
    ],
    ids=["revoked", "revoke-fails-row-kept", "no-temporary-account"],
)
def test_result_completes_the_run_and_revokes_its_credentials(
    gateway, org, user, python_code, access_key, delete_error, revoked, row_left
):
    gateway.delete_error = delete_error
    result = PythonCodeResult.objects.create(
        execution_id="exec-1", org_id=org.id, created_by=user, python_code=python_code,
        status=PythonCodeResult.Status.PENDING,
    )
    if access_key:
        TemporaryStorageAccount.objects.create(python_code_result=result, access_key=access_key)

    _deliver_result("exec-1")

    assert gateway.deleted == revoked
    assert _temporary_accounts("exec-1").exists() is row_left
    result.refresh_from_db()
    assert result.status == PythonCodeResult.Status.COMPLETED


@pytest.mark.django_db
def test_a_test_run_asks_for_its_result_on_django_apps_own_channel(
    gateway, org, user, python_code, sandbox_intake
):
    _, submitted = _run(python_code, org, user, sandbox_intake)

    (task,) = submitted
    assert task["reply_to"] == "django"


@pytest.mark.django_db
def test_a_result_for_a_run_that_is_no_longer_pending_revokes_nothing(
    gateway, org, user, python_code
):
    """A late or duplicate result finishes nothing, so it must not touch the run's credentials."""
    result = PythonCodeResult.objects.create(
        execution_id="exec-1", org_id=org.id, created_by=user, python_code=python_code,
        status=PythonCodeResult.Status.COMPLETED,
    )
    TemporaryStorageAccount.objects.create(python_code_result=result, access_key="temp-key")

    _deliver_result("exec-1")

    assert gateway.deleted == []
    assert _temporary_accounts("exec-1").exists()


@pytest.mark.django_db
def test_a_result_whose_save_fails_still_revokes_its_credentials(gateway, org, user, python_code):
    """The sandbox has finished the run, so its credentials must not outlive a failed save."""
    result = PythonCodeResult.objects.create(
        execution_id="exec-1", org_id=org.id, created_by=user, python_code=python_code,
        status=PythonCodeResult.Status.PENDING,
    )
    TemporaryStorageAccount.objects.create(python_code_result=result, access_key="temp-key")

    with patch.object(
        RunPythonCodeService, "save_execution_result", side_effect=RuntimeError("database is down")
    ):
        _deliver_result("exec-1")

    assert gateway.deleted == ["temp-key"]
