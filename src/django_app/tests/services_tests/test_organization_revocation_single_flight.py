"""One revocation of an organization's run storage runs at a time, across processes.

A burst of bucket notifications, or the incomplete-upload check running next to them, would
otherwise revoke and reconcile the same accounts over and over at once. A call finding a
revocation of the same organization in progress returns without revoking anything; one of
another organization is not held up. The lock is released when the revocation ends.

Real service and database; a second database connection stands for another process holding
the lock. Fake storage admin API and in-memory storage backend.
"""

from types import SimpleNamespace
from unittest.mock import patch

import psycopg
import pytest
from django.db import connection
from src.shared.models.storage_scope import StorageAction
from storage_credentials.models import TemporaryStorageAccount
from storage_credentials.services import session_credential_service as service_module
from storage_credentials.services.session_credential_service import (
    ORGANIZATION_REVOCATION_LOCK_NAMESPACE,
    session_credential_service,
)
from tables.models import PythonCodeResult

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.services_tests.test_run_code_storage_credentials import (
    GATEWAY_PATH,
    ORG_CREDENTIALS_PATH,
    FakeStorageGateway,
)
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _storage_settings(settings):
    settings.STORAGE_BUCKET_NAME = "bucket"
    settings.ORG_STORAGE_QUOTA = 10**9


@pytest.fixture(autouse=True)
def backend(monkeypatch):
    in_memory = InMemoryStorageBackend(organization_prefix="")
    monkeypatch.setattr(service_module, "get_storage_backend", lambda organization_prefix="": in_memory)
    return in_memory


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
def other_process():
    """A second database session, as another django process would hold."""
    database = connection.settings_dict
    with psycopg.connect(
        host=database["HOST"],
        port=database["PORT"],
        user=database["USER"],
        password=database["PASSWORD"],
        dbname=database["NAME"],
        autocommit=True,
    ) as other:
        yield other


def _try_lock(session, org_id: int) -> bool:
    (acquired,) = session.execute(
        "SELECT pg_try_advisory_lock(%s, %s)", [ORGANIZATION_REVOCATION_LOCK_NAMESPACE, org_id]
    ).fetchone()
    return acquired


def _unlock(session, org_id: int) -> None:
    session.execute(
        "SELECT pg_advisory_unlock(%s, %s)", [ORGANIZATION_REVOCATION_LOCK_NAMESPACE, org_id]
    )


def _start_test_run(org, execution_id: str) -> None:
    result = PythonCodeResult.objects.create(
        execution_id=execution_id, org_id=org.id, status=PythonCodeResult.Status.PENDING
    )
    own_folder = f"test-runs/{execution_id}/"
    session_credential_service.issue_for_test_run(
        result,
        [own_folder],
        org.id,
        own_paths=[own_folder],
        shared_actions=frozenset(StorageAction),
    )


def test_a_revocation_in_progress_elsewhere_makes_a_second_one_return_without_revoking(
    gateway, other_process, acme
):
    _start_test_run(acme, "run-1")
    assert _try_lock(other_process, acme.id)

    session_credential_service.revoke_for_organization(acme.id)

    assert gateway.deleted == []
    assert TemporaryStorageAccount.objects.count() == 1


def test_a_revocation_of_another_organization_is_not_held_up(gateway, other_process, acme, beta):
    _start_test_run(beta, "run-1")
    assert _try_lock(other_process, acme.id)

    session_credential_service.revoke_for_organization(beta.id)

    assert gateway.deleted == ["temp-access-1"]


def test_the_lock_is_released_when_the_revocation_ends(gateway, other_process, acme):
    _start_test_run(acme, "run-1")

    session_credential_service.revoke_for_organization(acme.id)

    assert gateway.deleted == ["temp-access-1"]
    assert _try_lock(other_process, acme.id)
    _unlock(other_process, acme.id)


def test_the_lock_is_released_when_the_revocation_fails(gateway, other_process, acme, monkeypatch):
    _start_test_run(acme, "run-1")

    def failing_revoke(**kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(session_credential_service, "_revoke_and_delete", failing_revoke)

    with pytest.raises(RuntimeError):
        session_credential_service.revoke_for_organization(acme.id)

    assert _try_lock(other_process, acme.id)
    _unlock(other_process, acme.id)


def test_a_revocation_runs_once_the_other_one_has_ended(gateway, other_process, acme):
    _start_test_run(acme, "run-1")
    assert _try_lock(other_process, acme.id)
    session_credential_service.revoke_for_organization(acme.id)
    _unlock(other_process, acme.id)

    session_credential_service.revoke_for_organization(acme.id)

    assert gateway.deleted == ["temp-access-1"]
    assert not TemporaryStorageAccount.objects.exists()
