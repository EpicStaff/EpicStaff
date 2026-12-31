"""When a run ends, what its code left under the folders it was granted joins the file index.

Python code can write with no report at all (boto3 direct), so before a run's account is
revoked the granted folders are reconciled from storage itself. That makes the files visible
and their bytes count toward the org's quota. A reconcile failure never blocks the revocation.

Real services and database, in-memory storage backend, fake storage admin API.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from storage_credentials.models import TemporaryStorageAccount
from storage_credentials.services import session_credential_service as service_module
from storage_credentials.services.session_credential_service import session_credential_service
from tables.models import PythonCodeResult, StorageFile
from tables.services.machine_file_access.file_access_entries import CompiledFileAccess
from tables.services.storage_service.quota import org_used_bytes

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.services_tests.test_run_code_storage_credentials import (
    GATEWAY_PATH,
    ORG_CREDENTIALS_PATH,
    FakeStorageGateway,
)
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend

pytestmark = pytest.mark.django_db

OWN_FOLDER = "test-runs/function-1/"


@pytest.fixture(autouse=True)
def _bucket(settings):
    settings.STORAGE_BUCKET_NAME = "bucket"
    settings.ORG_STORAGE_QUOTA = 10**9


@pytest.fixture
def gateway():
    fake = FakeStorageGateway()
    with (
        patch(GATEWAY_PATH, fake),
        patch(
            ORG_CREDENTIALS_PATH,
            return_value=SimpleNamespace(access_key="org-access", secret_key="org-secret"),
        ),
    ):
        yield fake


@pytest.fixture
def backend(monkeypatch):
    in_memory = InMemoryStorageBackend(organization_prefix="")
    monkeypatch.setattr(service_module, "get_storage_backend", lambda organization_prefix="": in_memory)
    return in_memory


def _start(org, user, shared_paths=()) -> str:
    """Mint a test run's account over the run folder and `shared_paths`; returns the execution id."""
    result = PythonCodeResult.objects.create(
        execution_id="exec-end", org_id=org.id, status=PythonCodeResult.Status.COMPLETED
    )
    session_credential_service.issue_for_test_run(
        result,
        access=CompiledFileAccess(
            entries=tuple(
                StorageAccessEntry(path=path, allowed_actions=set(StorageAction), denied_actions=set())
                for path in sorted(shared_paths)
            )
        ),
        org_id=org.id,
        own_paths=[OWN_FOLDER],
    )
    return result.execution_id


def _store(backend, org, path: str, size: int) -> None:
    backend.put_bytes(f"org_{org.id}/{path}", b"x" * size)


def _indexed(org) -> dict[str, int | None]:
    return {
        row.path: row.size for row in StorageFile.objects.filter(org=org, item_type="file")
    }


def test_an_unreported_object_in_a_granted_folder_is_indexed_and_counted_when_the_run_ends(
    gateway, backend, acme, member_only
):
    execution_id = _start(acme, member_only)
    _store(backend, acme, f"{OWN_FOLDER}sneaky.bin", 25)
    _store(backend, acme, "elsewhere/other.bin", 40)

    session_credential_service.revoke_for_test_run(execution_id)

    assert _indexed(acme) == {f"{OWN_FOLDER}sneaky.bin": 25}
    assert org_used_bytes(acme.id) == 25
    assert not TemporaryStorageAccount.objects.exists()
    assert len(gateway.deleted) == 1


def test_a_granted_shared_folder_and_a_granted_single_file_are_synced_too(
    gateway, backend, acme, member_only
):
    execution_id = _start(acme, member_only, shared_paths=["reports/", "notes/todo.txt"])
    _store(backend, acme, "reports/new.csv", 7)
    _store(backend, acme, "notes/todo.txt", 3)
    _store(backend, acme, "notes/todo.txt.bak", 9)

    session_credential_service.revoke_for_test_run(execution_id)

    assert _indexed(acme) == {"reports/new.csv": 7, "notes/todo.txt": 3}


def test_the_sync_never_drops_a_row_for_an_object_missing_from_the_listing(
    gateway, backend, acme, member_only
):
    """Another upload may have created the row after the listing was taken; sweeping would
    make a live file vanish from the index and the quota. A row left behind by an
    unreported delete overcounts until the manual reconcile."""
    execution_id = _start(acme, member_only, shared_paths=["notes/todo.txt"])
    StorageFile.objects.create(
        org=acme, path=f"{OWN_FOLDER}concurrent.txt", name="concurrent.txt", item_type="file", size=4
    )
    StorageFile.objects.create(
        org=acme, path="notes/todo.txt", name="todo.txt", item_type="file", size=6
    )

    session_credential_service.revoke_for_test_run(execution_id)

    assert _indexed(acme) == {f"{OWN_FOLDER}concurrent.txt": 4, "notes/todo.txt": 6}
    assert not TemporaryStorageAccount.objects.exists()


def test_one_failing_granted_folder_skips_neither_the_others_nor_the_revocation(gateway, backend, acme, member_only):
    execution_id = _start(acme, member_only, shared_paths=["reports/"])
    _store(backend, acme, f"{OWN_FOLDER}kept.bin", 2)
    list_objects = backend.list_all_objects

    def failing_for_reports(prefix):
        if prefix.startswith("org_") and "reports" in prefix:
            raise ConnectionError("storage went away")
        return list_objects(prefix)

    backend.list_all_objects = failing_for_reports

    session_credential_service.revoke_for_test_run(execution_id)

    assert _indexed(acme) == {f"{OWN_FOLDER}kept.bin": 2}
    assert not TemporaryStorageAccount.objects.exists()
    assert len(gateway.deleted) == 1


def test_an_account_without_recorded_folders_is_revoked_without_reconciling(
    gateway, backend, acme, member_only
):
    result = PythonCodeResult.objects.create(
        execution_id="exec-old", org_id=acme.id, status=PythonCodeResult.Status.COMPLETED
    )
    TemporaryStorageAccount.objects.create(
        python_code_result=result, access_key="issued-before-folders-were-recorded"
    )
    _store(backend, acme, "test-runs/anything.bin", 3)

    session_credential_service.revoke_for_test_run("exec-old")

    assert gateway.deleted == ["issued-before-folders-were-recorded"]
    assert _indexed(acme) == {}
