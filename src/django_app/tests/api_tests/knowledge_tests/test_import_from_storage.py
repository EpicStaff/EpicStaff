from unittest.mock import patch

import pytest
from django.test import override_settings
from django.urls import reverse
from rest_framework import status

from knowledge.models import DocumentMetadata, SourceCollection
from tables.models import StorageFile
from tables.services.storage_service.manager import StorageManager
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend, seed_file, zip_bytes
from tests.error_envelope import error_codes, error_text
from tests.knowledge_content import stored_document_content, stored_document_bytes

pytestmark = pytest.mark.django_db

_VIEW_STORAGE_MANAGER = "knowledge.views.document_management_views.get_storage_manager"


class _BackendWithDownloadHook(InMemoryStorageBackend):
    """In-memory backend that runs a callback on every download."""

    def __init__(self, on_download):
        super().__init__(organization_prefix="")
        self._on_download = on_download

    def download(self, path: str) -> bytes:
        self._on_download()
        return super().download(path)


@pytest.fixture
def storage_manager():
    manager = StorageManager(InMemoryStorageBackend(organization_prefix=""))
    with patch(_VIEW_STORAGE_MANAGER, return_value=manager):
        yield manager


def _store(storage_manager, org, path: str, content: bytes) -> StorageFile:
    seed_file(storage_manager._backend, org.id, path, content)
    return StorageFile.objects.get(org=org, path=path)


def _url(collection_id) -> str:
    return reverse("document-import-from-storage", args=[collection_id])


def _post(client, collection, storage_file_ids):
    return client.post(
        _url(collection.collection_id), {"storage_file_ids": storage_file_ids}, format="json"
    )


def _document_count(collection) -> int:
    return DocumentMetadata.objects.filter(source_collection=collection).count()


class TestImportFromStorage:
    def test_imports_files_with_their_bytes(
        self, auth_client, storage_manager, default_org, empty_collection
    ):
        stored = _store(storage_manager, default_org, "reports/q3.txt", b"quarter three")

        response = _post(auth_client, empty_collection, [stored.id])

        assert response.status_code == status.HTTP_201_CREATED, response.data
        assert response.data["skipped"] == []
        [document_data] = response.data["documents"]
        assert document_data["file_name"] == "q3.txt"
        assert document_data["file_type"] == "txt"
        assert document_data["file_size"] == len(b"quarter three")
        assert document_data["source_collection"] == empty_collection.collection_id

        document = DocumentMetadata.objects.get(document_id=document_data["document_id"])
        assert stored_document_bytes(document) == b"quarter three"

        empty_collection.refresh_from_db()
        assert empty_collection.status == SourceCollection.SourceCollectionStatus.COMPLETED

    @override_settings(MAX_UPLOAD_FILE_SIZE=10)
    def test_folder_import_skips_what_cannot_be_imported(
        self, auth_client, storage_manager, default_org, empty_collection
    ):
        _store(storage_manager, default_org, "docs/a.txt", b"a")
        _store(storage_manager, default_org, "docs/nested/deeper/b.md", b"bb")
        sheet = _store(storage_manager, default_org, "docs/sheet.xlsx", b"xl")
        big = _store(storage_manager, default_org, "docs/big.txt", b"x" * 11)
        seen = _store(storage_manager, default_org, "docs/nested/seen.txt", b"seen")
        system_file = _store(storage_manager, default_org, "docs/system.txt", b"sys")
        StorageFile.objects.filter(id=system_file.id).update(is_system=True)
        DocumentMetadata.objects.create(
            source_collection=empty_collection,
            document_content=stored_document_content(b"seen"),
            file_name="seen.txt",
            file_type="txt",
            file_size=4,
        )
        folder = StorageFile.objects.get(org=default_org, path="docs/")

        response = _post(auth_client, empty_collection, [folder.id])

        assert response.status_code == status.HTTP_201_CREATED, response.data
        assert sorted(item["file_name"] for item in response.data["documents"]) == [
            "a.txt",
            "b.md",
        ]
        assert sorted(response.data["skipped"], key=lambda item: item["path"]) == [
            {"storage_file_id": big.id, "path": "docs/big.txt", "reason": "too_large"},
            {"storage_file_id": seen.id, "path": "docs/nested/seen.txt", "reason": "duplicate"},
            {
                "storage_file_id": sheet.id,
                "path": "docs/sheet.xlsx",
                "reason": "unsupported_type",
            },
        ]
        assert not DocumentMetadata.objects.filter(file_name="system.txt").exists()

    @override_settings(MAX_UPLOAD_FILE_SIZE=10)
    def test_everything_skipped_is_400_nothing_to_import_with_skipped(
        self, auth_client, storage_manager, default_org, empty_collection
    ):
        sheet = _store(storage_manager, default_org, "docs/sheet.xlsx", b"xl")
        big = _store(storage_manager, default_org, "docs/big.txt", b"x" * 11)

        response = _post(auth_client, empty_collection, [sheet.id, big.id])

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert error_codes(response.data) == ["nothing_to_import"]
        [error] = response.data["errors"]
        assert sorted(error["context"]["skipped"], key=lambda item: item["path"]) == [
            {"storage_file_id": big.id, "path": "docs/big.txt", "reason": "too_large"},
            {"storage_file_id": sheet.id, "path": "docs/sheet.xlsx", "reason": "unsupported_type"},
        ]
        assert _document_count(empty_collection) == 0

    @pytest.mark.parametrize(
        ("limit_setting", "limit", "file_count", "file_size"),
        [("MAX_ARCHIVE_ENTRIES", 2, 3, 1), ("MAX_UPLOAD_TOTAL_SIZE", 10, 2, 6)],
        ids=["over-the-count-limit", "over-the-total-size-limit"],
    )
    def test_over_an_import_limit_is_400_and_imports_nothing(
        self,
        auth_client,
        storage_manager,
        default_org,
        empty_collection,
        limit_setting,
        limit,
        file_count,
        file_size,
    ):
        with override_settings(**{limit_setting: limit}):
            ids = [
                _store(storage_manager, default_org, f"file{index}.txt", b"x" * file_size).id
                for index in range(file_count)
            ]

            response = _post(auth_client, empty_collection, ids)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert error_codes(response.data) == ["storage_import_limit_exceeded"]
        assert _document_count(empty_collection) == 0

    @override_settings(MAX_ARCHIVE_UNCOMPRESSED_SIZE=100)
    def test_file_rejected_by_upload_validation_is_400_upload_rejected(
        self, auth_client, storage_manager, default_org, empty_collection
    ):
        # A DOCX is a ZIP. What it unpacks to is known only from its downloaded
        # bytes, so it passes the pre-download screening and reaches validation.
        docx = _store(
            storage_manager,
            default_org,
            "report.docx",
            zip_bytes({"word/document.xml": b"A" * 500}),
        )

        response = _post(auth_client, empty_collection, [docx.id])

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert error_codes(response.data) == ["upload_rejected"]
        assert _document_count(empty_collection) == 0

    def test_duplicate_ids_are_imported_once(
        self, auth_client, storage_manager, default_org, empty_collection
    ):
        stored = _store(storage_manager, default_org, "a.txt", b"a")

        response = _post(auth_client, empty_collection, [stored.id, stored.id])

        assert response.status_code == status.HTTP_201_CREATED, response.data
        assert len(response.data["documents"]) == 1
        assert _document_count(empty_collection) == 1

    @override_settings(MAX_ARCHIVE_ENTRIES=1)
    def test_more_ids_than_the_selection_cap_is_400(
        self, auth_client, storage_manager, empty_collection
    ):
        # The cap is max_storage_selection(): 2 per allowed file, so 2 here.
        response = _post(auth_client, empty_collection, [1, 2, 3])

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "storage_file_ids" in error_text(response.data)

    def test_unknown_storage_id_is_404_and_imports_nothing(
        self, auth_client, storage_manager, default_org, empty_collection
    ):
        stored = _store(storage_manager, default_org, "a.txt", b"a")

        response = _post(auth_client, empty_collection, [stored.id, stored.id + 10_000])

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert _document_count(empty_collection) == 0

    # A binned collection keeps its row with active=False; a purged one has no
    # row. Both must give the same generic 404.
    @pytest.mark.parametrize("delete_mode", ["binned", "purged"])
    def test_collection_deleted_mid_request_is_404(
        self, auth_client, default_org, empty_collection, delete_mode
    ):
        def delete_collection_before_write():
            if SourceCollection.objects.filter(
                collection_id=empty_collection.collection_id
            ).exists():
                empty_collection.delete()
                if delete_mode == "purged":
                    SourceCollection.all_objects.get(pk=empty_collection.pk).purge()

        manager = StorageManager(_BackendWithDownloadHook(delete_collection_before_write))
        stored = _store(manager, default_org, "late.txt", b"late")

        with patch(_VIEW_STORAGE_MANAGER, return_value=manager):
            response = _post(auth_client, empty_collection, [stored.id])

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert error_codes(response.data) == ["not_found"]
        assert not DocumentMetadata.objects.filter(file_name="late.txt").exists()
