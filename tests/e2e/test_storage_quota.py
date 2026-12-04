"""Org storage quota: how the bytes an organization may still upload are counted.

The quota is one deployment setting (`DJANGO_ORG_STORAGE_QUOTA`, 50 GB in the test stack),
applied to every organization separately; there is no per-organization value to set through
the admin API, and uploading past 50 GB is not something a test can do. So the refusal itself
(413 `storage_quota_exceeded`) is not covered here. What the black box can show is the
accounting behind it, read from `GET /api/storage/upload-limits/` (`free_bytes`), on
organizations created for this module so nothing else writes to them:

- an upload takes its size off `free_bytes` of its own organization only;
- a copy takes bytes again, a move takes none;
- a deleted file still counts (it sits in the storage bin, its bytes are stored), and so does
  a restored one;
- purging the bin for good (superadmin, never an API key) gives the bytes back.
"""

from collections.abc import Iterator

import pytest

from helpers.api import BASE_URL, ApiClient
from helpers.bootstrap import unique_suffix
from helpers.redaction import Secret
from helpers.storage_files import BIN_PATH, bin_entry, delete, free_bytes, make_folder, restore, upload

FILE_SIZE = 4096
CONTENT = b"q" * FILE_SIZE


def new_org_client(
    superadmin_client: ApiClient, superadmin_access_token: Secret, prefix: str
) -> Iterator[ApiClient]:
    organization = superadmin_client.post(
        "/api/admin/organizations/", json={"name": f"{prefix}-{unique_suffix()}"}, expect=201
    ).json()
    client = ApiClient.with_jwt(BASE_URL, superadmin_access_token, organization["id"])
    yield client
    client.close()


@pytest.fixture(scope="module")
def quota_client(superadmin_client: ApiClient, superadmin_access_token: Secret) -> Iterator[ApiClient]:
    yield from new_org_client(superadmin_client, superadmin_access_token, "e2e-quota")


@pytest.fixture(scope="module")
def bystander_client(superadmin_client: ApiClient, superadmin_access_token: Secret) -> Iterator[ApiClient]:
    """Another organization that stays untouched: its quota must not move."""
    yield from new_org_client(superadmin_client, superadmin_access_token, prefix="e2e-quota-bystander")


@pytest.fixture(scope="module")
def full_quota(bystander_client: ApiClient) -> int:
    """The quota of an organization nothing was uploaded to, as its `free_bytes`."""
    quota = free_bytes(bystander_client)
    assert quota > FILE_SIZE * 10
    return quota


def test_upload_takes_its_size_off_the_free_bytes_of_its_own_org_only(
    quota_client: ApiClient, bystander_client: ApiClient, full_quota: int
) -> None:
    before = free_bytes(quota_client)

    upload(quota_client, f"e2e-quota-upload-{unique_suffix()}", "first.bin", CONTENT)

    assert free_bytes(quota_client) == before - FILE_SIZE
    assert free_bytes(bystander_client) == full_quota


def test_copy_takes_bytes_again_and_move_takes_none(quota_client: ApiClient) -> None:
    folder = f"e2e-quota-copy-{unique_suffix()}"
    upload(quota_client, folder, "source.bin", CONTENT)
    make_folder(quota_client, f"{folder}-copy")
    make_folder(quota_client, f"{folder}-move")
    after_upload = free_bytes(quota_client)

    quota_client.post("/api/storage/copy/", json={"from_path": f"{folder}/source.bin", "to_path": f"{folder}-copy"})
    assert free_bytes(quota_client) == after_upload - FILE_SIZE

    quota_client.post("/api/storage/move/", json={"from_path": f"{folder}/source.bin", "to_path": f"{folder}-move"})
    assert free_bytes(quota_client) == after_upload - FILE_SIZE


def test_deleted_file_still_counts_until_the_bin_is_purged(quota_client: ApiClient) -> None:
    folder = f"e2e-quota-bin-{unique_suffix()}"
    path = f"{folder}/binned.bin"
    before_upload = free_bytes(quota_client)
    upload(quota_client, folder, "binned.bin", CONTENT)
    after_upload = free_bytes(quota_client)
    assert after_upload == before_upload - FILE_SIZE

    delete(quota_client, path)

    # Binned bytes are still stored: leaving them out would let an org delete and upload again.
    assert free_bytes(quota_client) == after_upload

    entry = bin_entry(quota_client, path)
    assert entry is not None
    restore(quota_client, entry["id"])
    assert free_bytes(quota_client) == after_upload

    delete(quota_client, path)
    entry = bin_entry(quota_client, path)
    assert entry is not None
    purged = quota_client.post(f"{BIN_PATH}purge/", json={"ids": [entry["id"]]}).json()
    assert purged["failed"] == []
    assert free_bytes(quota_client) == before_upload


def test_api_key_cannot_purge_the_bin(user_client: ApiClient) -> None:
    """Purging is for a signed-in superadmin only; the key is refused before it touches anything."""
    response = user_client.post(f"{BIN_PATH}purge/", json={"all": True}, expect=None)
    assert response.status_code == 403
