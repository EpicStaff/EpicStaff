import pytest
from django.test import override_settings

from tables.exceptions import StorageQuotaExceeded
from tables.models import StorageFile
from tables.services.storage_service.manager import StorageManager
from tables.services.storage_service.quota import org_writable_bytes, record_files_within_quota
from tables.services.storage_service.recycle_bin import StorageRecycleBinService
from tables.services.storage_service.dataclasses import BinPurgeGrant
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend

pytestmark = pytest.mark.django_db


@pytest.fixture
def recycle_bin():
    return StorageRecycleBinService(StorageManager(InMemoryStorageBackend()))


def _file_row(org, path: str, size: int | None, item_type: str = "file") -> None:
    StorageFile.objects.create(org=org, path=path, name=path, item_type=item_type, size=size)


@override_settings(ORG_STORAGE_QUOTA=1000)
def test_a_write_filling_the_quota_exactly_is_recorded_and_one_more_byte_is_refused(
    org, recycle_bin
):
    _file_row(org, "a", 900)
    _file_row(org, "d/", None, item_type="folder")

    record_files_within_quota(org.id, [("b.txt", 100)], recycle_bin=recycle_bin, bin_purge=None)

    assert StorageFile.objects.get(org=org, path="b.txt").size == 100
    with pytest.raises(StorageQuotaExceeded):
        record_files_within_quota(org.id, [("c.txt", 1)], recycle_bin=recycle_bin, bin_purge=None)
    assert not StorageFile.objects.filter(org=org, path="c.txt").exists()


@override_settings(ORG_STORAGE_QUOTA=1000)
def test_an_org_already_over_its_quota_has_nothing_writable(org):
    _file_row(org, "a", 1200)

    assert org_writable_bytes(org.id, bin_purge=BinPurgeGrant(actor="user 1", purgeable=lambda entries: entries)) == 0
