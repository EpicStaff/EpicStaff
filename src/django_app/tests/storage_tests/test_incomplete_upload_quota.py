"""The parts of multipart uploads never completed count against the organization's quota.

No object, listing or notification shows those parts, so run code could park bytes outside
the quota. They count in full, except those of an upload the app itself started, which count
only beyond the live row at their path: the app writes that row before it completes the
upload, and a replace keeps the old row until then, so those bytes are counted once. An
organization over its quota by this count gets no new temporary storage account, and the
periodic check takes away every one it has. At exactly the quota nothing is refused or
revoked; one byte over is.

Real services and database, in-memory storage backend and Redis, fake storage admin API.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from src.shared.models.storage_scope import StorageAction
from storage_credentials.exceptions import (
    OrganizationStorageFullError,
    TemporaryCredentialIssueError,
)
from storage_credentials.models import TemporaryStorageAccount
from storage_credentials.services import session_credential_service as service_module
from storage_credentials.services.session_credential_service import session_credential_service
from tables.models import PythonCodeResult, StorageFile
from tables.services.storage_service import quota
from tables.services.storage_service.app_multipart_uploads import record_app_upload
from tables.services.storage_service.base import StorageUnreachable
from tables.services.storage_service.incomplete_upload_check import check_incomplete_uploads
from tables.services.storage_service.quota import org_incomplete_upload_bytes

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.services_tests.test_run_code_storage_credentials import (
    GATEWAY_PATH,
    ORG_CREDENTIALS_PATH,
    FakeStorageGateway,
)
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("django_redis")]

QUOTA = 100


class RecordingStore(InMemoryStorageBackend):
    """In-memory store that records which prefixes the uploads were listed under, can fail
    a listing, and can run a callback while it lists."""

    def __init__(self):
        super().__init__(organization_prefix="")
        self.listed_prefixes: list[str] = []
        self.listing_errors: dict[str, BaseException] = {}
        self.while_listing = None

    def incomplete_upload_parts(self, prefix: str):
        self.listed_prefixes.append(prefix)
        if prefix in self.listing_errors:
            raise self.listing_errors[prefix]
        uploads = super().incomplete_upload_parts(prefix)
        if self.while_listing is not None:
            self.while_listing()
        return uploads


@pytest.fixture(autouse=True)
def _storage_settings(settings):
    settings.STORAGE_BUCKET_NAME = "bucket"
    settings.ORG_STORAGE_QUOTA = QUOTA


@pytest.fixture
def store(monkeypatch):
    recording = RecordingStore()
    for module in (quota, service_module):
        monkeypatch.setattr(module, "get_storage_backend", lambda organization_prefix="": recording)
    return recording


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


def _row(org, path: str, size: int) -> None:
    StorageFile.objects.create(
        org=org, path=path, name=path.rsplit("/", 1)[-1], item_type="file", size=size
    )


def _park(store, org, path: str, part_bytes: int, *, by_app: bool = False) -> None:
    """An upload to `path` started and never completed, its parts taking `part_bytes`; run
    code's unless `by_app`."""
    key = f"org_{org.id}/{path}"
    upload_id = f"upload-{len(store.incomplete_uploads) + 1}"
    store.incomplete_uploads.append(key)
    store.incomplete_upload_part_bytes[key] = part_bytes
    store.incomplete_upload_ids[key] = upload_id
    if by_app:
        record_app_upload(upload_id)


def _start_test_run(org, execution_id: str) -> None:
    result = PythonCodeResult.objects.create(
        execution_id=execution_id, org_id=org.id, status=PythonCodeResult.Status.PENDING
    )
    own_folder = f"test-runs/{execution_id}/"
    session_credential_service.issue_for_test_run(
        result,
        [own_folder, "reports/"],
        org.id,
        own_paths=[own_folder],
        shared_actions=frozenset(StorageAction),
    )


def _access_keys(org) -> list[str]:
    return sorted(
        TemporaryStorageAccount.objects.filter(python_code_result__org_id=org.id).values_list(
            "access_key", flat=True
        )
    )


# --- Counting -------------------------------------------------------------------------------


APP, RUN_CODE = True, False


@pytest.mark.parametrize(
    ("rows", "parked", "expected"),
    [
        ({}, {"reports/new.bin": (40, APP)}, 40),
        ({}, {"reports/new.bin": (40, RUN_CODE)}, 40),
        ({"reports/big.bin": 30}, {"reports/big.bin": (30, APP)}, 0),
        ({"reports/big.bin": 30}, {"reports/big.bin": (45, APP)}, 15),
        ({"reports/big.bin": 50}, {"reports/big.bin": (20, APP)}, 0),
        ({"reports/big.bin": 30}, {"reports/big.bin": (30, APP), "reports/new.bin": (7, APP)}, 7),
        ({"reports/big.bin": 30}, {"reports/big.bin": (30, RUN_CODE)}, 30),
        ({"reports/big.bin": 50}, {"reports/big.bin": (20, RUN_CODE)}, 20),
        (
            {"reports/big.bin": 30},
            {"reports/big.bin": (30, RUN_CODE), "reports/new.bin": (5, APP)},
            35,
        ),
        ({"reports/other.bin": 30}, {"reports/new.bin": (12, APP)}, 12),
        ({}, {}, 0),
    ],
    ids=[
        "app-new-key-counts-fully",
        "run-code-new-key-counts-fully",
        "app-replace-of-the-same-size-counts-nothing",
        "app-replace-by-a-larger-file-counts-the-difference",
        "app-replace-by-a-smaller-file-counts-nothing",
        "app-replace-and-app-new-key",
        "run-code-upload-to-an-existing-key-counts-fully",
        "run-code-upload-smaller-than-the-row-counts-fully",
        "run-code-and-app-uploads-together",
        "a-row-at-another-path-nets-nothing",
        "no-upload",
    ],
)
def test_only_the_app_s_uploads_are_netted_against_the_live_row(
    store, acme, rows, parked, expected
):
    for path, size in rows.items():
        _row(acme, path, size)
    for path, (part_bytes, by_app) in parked.items():
        _park(store, acme, path, part_bytes, by_app=by_app)

    assert org_incomplete_upload_bytes(acme.id) == expected


def test_another_organization_s_uploads_and_rows_are_not_counted(store, acme, beta):
    _park(store, beta, "reports/big.bin", 70, by_app=True)
    _row(beta, "reports/mine.bin", 50)
    _park(store, acme, "reports/mine.bin", 50, by_app=True)

    assert org_incomplete_upload_bytes(acme.id) == 50


def test_a_row_written_while_the_uploads_are_listed_is_netted_against_its_parts(store, acme):
    """An app upload writes its row just before it completes; read before the listing, the
    rows would miss it and the parts would count on top of the new row."""
    _park(store, acme, "reports/big.bin", 60, by_app=True)
    store.while_listing = lambda: _row(acme, "reports/big.bin", 60)

    assert org_incomplete_upload_bytes(acme.id) == 0


# --- The mint -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("parked", "refused"),
    [(QUOTA - 60, False), (QUOTA - 60 + 1, True)],
    ids=["exactly-at-quota", "one-byte-over"],
)
def test_the_mint_counts_parked_parts_with_the_rows(store, gateway, acme, parked, refused):
    _row(acme, "reports/kept.bin", 60)
    _park(store, acme, "test-runs/earlier/parked.bin", parked)

    if refused:
        with pytest.raises(OrganizationStorageFullError):
            _start_test_run(acme, "run-1")
    else:
        _start_test_run(acme, "run-1")

    assert len(gateway.created) == (0 if refused else 1)
    assert TemporaryStorageAccount.objects.exists() is not refused


def test_a_file_being_replaced_within_the_quota_does_not_refuse_the_mint(store, gateway, acme):
    _row(acme, "reports/big.bin", 80)
    _park(store, acme, "reports/big.bin", 90, by_app=True)

    _start_test_run(acme, "run-1")

    assert len(gateway.created) == 1


def test_run_code_parking_parts_under_a_file_it_wrote_is_refused_the_mint(store, gateway, acme):
    """A run wrote a file, then started an upload to the same key and never completed it:
    the parts are bytes on top of the file, not a replace the app admitted."""
    _row(acme, "reports/big.bin", 60)
    _park(store, acme, "reports/big.bin", 41)

    with pytest.raises(OrganizationStorageFullError):
        _start_test_run(acme, "run-1")

    assert gateway.created == []


def test_uploads_count_in_full_when_the_app_s_uploads_cannot_be_read(
    store, gateway, acme, unreachable_django_redis
):
    _row(acme, "reports/big.bin", 60)
    _park(store, acme, "reports/big.bin", 41)

    with pytest.raises(OrganizationStorageFullError):
        _start_test_run(acme, "run-1")


def test_another_organization_s_parked_parts_do_not_refuse_the_mint(store, gateway, acme, beta):
    _park(store, beta, "reports/big.bin", QUOTA + 1)

    _start_test_run(acme, "run-1")

    assert len(gateway.created) == 1


def test_the_mint_fails_when_the_uploads_cannot_be_listed(store, gateway, acme):
    store.listing_errors[f"org_{acme.id}/"] = StorageUnreachable("storage went away")

    with pytest.raises(TemporaryCredentialIssueError):
        _start_test_run(acme, "run-1")

    assert gateway.created == []
    assert not TemporaryStorageAccount.objects.exists()


# --- The periodic check ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("parked", "revoked"),
    [(QUOTA - 60, False), (QUOTA - 60 + 1, True)],
    ids=["exactly-at-quota", "one-byte-over"],
)
def test_parked_parts_over_the_quota_revoke_every_account_of_the_organization(
    store, gateway, acme, parked, revoked
):
    _start_test_run(acme, "run-1")
    _start_test_run(acme, "run-2")
    _row(acme, "reports/kept.bin", 60)
    _park(store, acme, "test-runs/run-1/parked.bin", parked)

    check_incomplete_uploads()

    assert sorted(gateway.deleted) == (["temp-access-1", "temp-access-2"] if revoked else [])
    assert _access_keys(acme) == ([] if revoked else ["temp-access-1", "temp-access-2"])


def test_a_revoked_run_s_parked_upload_in_its_own_folder_is_aborted(store, gateway, acme):
    _start_test_run(acme, "run-1")
    own = f"org_{acme.id}/test-runs/run-1/parked.bin"
    shared = f"org_{acme.id}/reports/parked.bin"
    _park(store, acme, "test-runs/run-1/parked.bin", QUOTA)
    _park(store, acme, "reports/parked.bin", 1)

    check_incomplete_uploads()

    assert store.incomplete_uploads == [shared]
    assert own not in store.incomplete_upload_part_bytes


def test_a_file_being_replaced_within_the_quota_revokes_nothing(store, gateway, acme):
    _start_test_run(acme, "run-1")
    _row(acme, "reports/big.bin", 80)
    _park(store, acme, "reports/big.bin", 90, by_app=True)

    check_incomplete_uploads()

    assert gateway.deleted == []
    assert _access_keys(acme) == ["temp-access-1"]


def test_run_code_parking_parts_under_a_file_it_wrote_revokes_every_account(store, gateway, acme):
    _start_test_run(acme, "run-1")
    _row(acme, "test-runs/run-1/big.bin", 60)
    _park(store, acme, "test-runs/run-1/big.bin", 41)

    check_incomplete_uploads()

    assert gateway.deleted == ["temp-access-1"]
    assert _access_keys(acme) == []


def test_an_organization_over_its_quota_by_rows_alone_is_left_to_the_notifications(
    store, gateway, acme
):
    """With no parked bytes the rows alone decide, and the bucket notifications already act
    on them."""
    _start_test_run(acme, "run-1")
    _row(acme, "reports/big.bin", QUOTA + 1)

    check_incomplete_uploads()

    assert gateway.deleted == []


def test_another_organization_s_accounts_are_untouched(store, gateway, acme, beta):
    _start_test_run(acme, "run-1")  # temp-access-1
    _start_test_run(beta, "run-2")  # temp-access-2
    _park(store, acme, "reports/parked.bin", QUOTA + 1)

    check_incomplete_uploads()

    assert gateway.deleted == ["temp-access-1"]
    assert _access_keys(acme) == []
    assert _access_keys(beta) == ["temp-access-2"]


def test_an_organization_without_a_live_account_is_not_checked(store, gateway, acme, beta):
    _start_test_run(acme, "run-1")
    _park(store, beta, "reports/parked.bin", QUOTA + 1)
    store.listed_prefixes.clear()

    check_incomplete_uploads()

    assert store.listed_prefixes == [f"org_{acme.id}/"]
    assert gateway.deleted == []


def test_no_live_account_anywhere_lists_nothing(store, gateway, acme):
    _park(store, acme, "reports/parked.bin", QUOTA + 1)

    check_incomplete_uploads()

    assert store.listed_prefixes == []


def test_one_organization_failing_does_not_stop_the_others(store, gateway, acme, beta):
    _start_test_run(acme, "run-1")
    _start_test_run(beta, "run-2")
    first, second = sorted([acme, beta], key=lambda org: org.id)
    store.listing_errors[f"org_{first.id}/"] = RuntimeError("bad answer")
    _park(store, second, "reports/parked.bin", QUOTA + 1)

    check_incomplete_uploads()

    assert _access_keys(first) != []
    assert _access_keys(second) == []


def test_an_unreachable_store_stops_the_whole_check(store, gateway, acme, beta):
    _start_test_run(acme, "run-1")
    _start_test_run(beta, "run-2")
    first, second = sorted([acme, beta], key=lambda org: org.id)
    store.listing_errors[f"org_{first.id}/"] = StorageUnreachable("storage went away")
    _park(store, second, "reports/parked.bin", QUOTA + 1)
    store.listed_prefixes.clear()

    check_incomplete_uploads()

    assert store.listed_prefixes == [f"org_{first.id}/"]
    assert gateway.deleted == []
