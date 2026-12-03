"""DELETE /api/admin/organizations/<id>/: the organization's stored files go with it, or the delete does not happen."""

import pytest
from botocore.httpsession import URLLib3Session
from rest_framework import status

from rbac.models import Organization
from tables.exceptions import OrganizationStoragePurgeError
from tables.models.label_models import Label
from tables.services.organization_deletion import TablesOrganizationDeletion
from tables.services.storage_service.base import StorageUnreachable
from tables.services.storage_service.manager import StorageManager
from tests.error_envelope import error_codes
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend


class _Bucket:
    """One object store shared by every backend the delete opens, whatever prefix it scopes to."""

    def __init__(self):
        self.objects: dict = {}
        self.reachable = True

    def backend(self, organization_prefix: str = "", **_):
        bucket = self

        class _BucketBackend(InMemoryStorageBackend):
            def delete_prefix(self, prefix: str) -> None:
                if not bucket.reachable:
                    raise StorageUnreachable("storage went away")
                super().delete_prefix(prefix)

        backend = _BucketBackend(organization_prefix=organization_prefix)
        backend._objects = self.objects
        return backend

    def keys_under(self, prefix: str) -> list[str]:
        return [key for key in self.objects if key.startswith(prefix)]


@pytest.fixture
def bucket(mocker):
    """Object storage is an external boundary: an in-memory bucket stands in for it."""
    shared = _Bucket()
    mocker.patch(
        "tables.services.organization_deletion.get_storage_backend", side_effect=shared.backend
    )
    return shared


@pytest.fixture(autouse=True)
def _no_storage_user_deprovision(mocker):
    # Removing the org's storage IAM user talks to the MinIO admin API.
    mocker.patch(
        "rbac.governance.organizations.org_storage_provisioning_service.deprovision_for_organization"
    )


def _seed_files(bucket: _Bucket, organization: Organization) -> None:
    backend = bucket.backend(organization_prefix=StorageManager.organization_prefix(organization.pk))
    backend.put_bytes("report.pdf", b"secret report")
    backend.put_bytes(".recycle-bin/batch/old.txt", b"deleted earlier")


@pytest.fixture
def delete_org(client_as, superadmin, django_capture_on_commit_callbacks):
    """DELETE the organization as a superadmin, running whatever the delete defers until commit."""

    def _delete(organization: Organization):
        with django_capture_on_commit_callbacks(execute=True):
            return client_as(superadmin).delete(
                f"/api/admin/organizations/{organization.pk}/",
                {"verification_phrase": f"delete-{organization.name}"},
                format="json",
            )

    return _delete


@pytest.mark.django_db
def test_a_failed_storage_purge_keeps_the_organization_and_its_files(
    delete_org, acme, beta, bucket
):
    Label.objects.create(name="kept-label", org=acme)
    _seed_files(bucket, acme)
    bucket.reachable = False

    response = delete_org(acme)

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert error_codes(response.json()) == ["organization_storage_not_purged"]
    assert Organization.objects.filter(pk=acme.pk).exists()
    assert Label.objects.filter(org=acme).exists()
    assert len(bucket.keys_under(StorageManager.organization_prefix(acme.pk))) == 2


@pytest.mark.django_db
def test_retrying_once_storage_is_back_deletes_the_organization_and_all_its_files(
    delete_org, acme, beta, bucket
):
    _seed_files(bucket, acme)
    _seed_files(bucket, beta)
    bucket.reachable = False
    delete_org(acme)
    bucket.reachable = True

    response = delete_org(acme)

    assert response.status_code == status.HTTP_200_OK
    assert not Organization.objects.filter(pk=acme.pk).exists()
    assert bucket.keys_under(StorageManager.organization_prefix(acme.pk)) == []
    assert len(bucket.keys_under(StorageManager.organization_prefix(beta.pk))) == 2


@pytest.mark.django_db
def test_a_file_written_while_the_delete_is_in_flight_is_purged_after_commit(acme, bucket):
    """Agent writes do not wait for the organization row lock, so a file can land between the purge and the commit."""
    prefix = StorageManager.organization_prefix(acme.pk)
    _seed_files(bucket, acme)
    clean_up_after_commit = TablesOrganizationDeletion().sweep(acme)
    bucket.backend(organization_prefix=prefix).put_bytes("late.txt", b"uploaded mid-delete")

    clean_up_after_commit()

    assert bucket.keys_under(prefix) == []


@pytest.mark.django_db
def test_a_failed_purge_after_commit_does_not_raise(acme, bucket):
    prefix = StorageManager.organization_prefix(acme.pk)
    clean_up_after_commit = TablesOrganizationDeletion().sweep(acme)
    bucket.backend(organization_prefix=prefix).put_bytes("late.txt", b"uploaded mid-delete")
    bucket.reachable = False

    clean_up_after_commit()

    assert bucket.keys_under(prefix) == [f"{prefix}late.txt"]


@pytest.fixture
def unreachable_storage(settings):
    """Point the real S3 backend at a closed local port, so every connect is refused at once."""
    settings.STORAGE_ENDPOINT = "http://127.0.0.1:1"


@pytest.mark.django_db
def test_an_unreachable_store_refuses_the_purge_after_one_attempt(
    acme, unreachable_storage, mocker
):
    """The purge runs under row locks held across every organization, so it must not wait out retries."""
    sent_requests = mocker.spy(URLLib3Session, "send")

    with pytest.raises(OrganizationStoragePurgeError):
        TablesOrganizationDeletion().sweep(acme)

    assert sent_requests.call_count == 1


@pytest.mark.django_db
def test_an_unreachable_store_leaves_the_file_count_out_of_the_delete_report_after_one_attempt(
    acme, unreachable_storage, mocker
):
    """The delete counts files inside its transaction, holding a DB connection while it waits."""
    sent_requests = mocker.spy(URLLib3Session, "send")

    assert TablesOrganizationDeletion().count_external_artifacts(acme) == {}
    assert sent_requests.call_count == 1
