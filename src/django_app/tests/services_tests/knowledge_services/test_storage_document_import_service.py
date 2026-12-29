import pytest
from django.test import override_settings
from loguru import logger

from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from knowledge.exceptions import (
    CollectionNotFoundException,
    NothingToImportException,
    StorageFilesNotFoundException,
    StorageImportLimitExceededException,
)
from knowledge.models import DocumentMetadata, SourceCollection
from tables.models import StorageFile
from knowledge.services.storage_document_import_service import (
    SkippedStorageFile,
    SkipReason,
    StorageDocumentImportService,
)
from tables.services.storage_service.manager import StorageManager
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend, seed_file
from tests.knowledge_content import stored_document_content

pytestmark = pytest.mark.django_db

_ACTOR = "user:42"


@pytest.fixture
def audit_log():
    """Messages of the storage-import audit lines logged during the test.

    loguru bypasses stdlib logging, so pytest's caplog does not see it; a
    temporary sink is added instead.
    """
    messages: list[str] = []
    handler_id = logger.add(
        lambda message: messages.append(message.record["message"]), level="INFO"
    )
    yield messages
    logger.remove(handler_id)


def _audit_lines(messages: list[str]) -> list[str]:
    return [message for message in messages if message.startswith("Storage import:")]


class _BackendWithDownloadHook(InMemoryStorageBackend):
    """In-memory backend that runs a callback on every download, to change
    state between the pre-download checks and the write."""

    def __init__(self, on_download):
        super().__init__(organization_prefix="")
        self._on_download = on_download

    def download(self, path: str) -> bytes:
        self._on_download()
        return super().download(path)


@pytest.fixture
def storage_manager():
    yield StorageManager(InMemoryStorageBackend(organization_prefix=""))


@pytest.fixture
def entity_permissions(admin_acme, acme):
    """What the Org Admin of Acme may do on single items: every file, with every action."""
    yield EntityPermissionResolver.for_user(admin_acme, acme.id)


@pytest.fixture
def import_service(storage_manager, entity_permissions):
    yield StorageDocumentImportService(storage_manager, entity_permissions=entity_permissions)


@pytest.fixture
def collection(acme):
    yield SourceCollection.objects.create(collection_name="target", org=acme)


def _store(storage_manager, org, path: str, content: bytes) -> StorageFile:
    seed_file(storage_manager._backend, org.id, path, content)
    return StorageFile.objects.get(org=org, path=path)


def _store_without_size(storage_manager, org, path: str, content: bytes) -> StorageFile:
    """A stored file whose index row has no size, as StorageFileSync.on_copy leaves it."""
    row = _store(storage_manager, org, path, content)
    StorageFile.objects.filter(id=row.id).update(size=None)
    row.refresh_from_db()
    return row


def _folder(org, path: str) -> StorageFile:
    return StorageFile.objects.get(org=org, path=path, item_type="folder")


def _index_only(org, path: str, size: int | None) -> StorageFile:
    """A storage index row whose object was never written to the backend."""
    return StorageFile.objects.create(
        org=org, path=path, name=path.rsplit("/", 1)[-1], item_type="file", size=size
    )


def _existing_document(collection, file_name: str, content: bytes) -> DocumentMetadata:
    return DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=stored_document_content(content),
        file_name=file_name,
        file_type=file_name.rsplit(".", 1)[-1],
        file_size=len(content),
    )


def _document_names(collection) -> list[str]:
    return sorted(
        DocumentMetadata.objects.filter(source_collection=collection).values_list(
            "file_name", flat=True
        )
    )


class TestImportFiles:
    def test_expands_folders_to_nested_files_only(
        self, import_service, storage_manager, acme, collection
    ):
        _store(storage_manager, acme, "docs/a.txt", b"a")
        _store(storage_manager, acme, "docs/deep/b.md", b"bb")
        _store(storage_manager, acme, "docs-archive/c.txt", b"ccc")

        result = import_service.import_files(
            _ACTOR, acme.id, collection.collection_id, [_folder(acme, "docs/").id], user=None
        )

        assert sorted(document.file_name for document in result.documents) == ["a.txt", "b.md"]

    def test_folder_expansion_stays_in_the_callers_org(
        self, import_service, storage_manager, acme, beta, collection
    ):
        _store(storage_manager, acme, "docs/mine.txt", b"mine")
        own_sheet = _store(storage_manager, acme, "docs/own.xlsx", b"xl")
        # Beta has a file at the same path as acme's, plus one of an unsupported
        # type. Expanding into beta would download acme's bytes for beta's
        # mine.txt (then skipped as a duplicate) and skip beta's sheet: the
        # documents would look right, and only `skipped` would show beta's ids.
        _store(storage_manager, beta, "docs/mine.txt", b"their bytes")
        _store(storage_manager, beta, "docs/secret.xlsx", b"xl")

        result = import_service.import_files(
            _ACTOR, acme.id, collection.collection_id, [_folder(acme, "docs/").id], user=None
        )

        assert [document.file_name for document in result.documents] == ["mine.txt"]
        assert result.skipped == [
            SkippedStorageFile(own_sheet.id, "docs/own.xlsx", SkipReason.UNSUPPORTED_TYPE)
        ]
        assert _document_names(collection) == ["mine.txt"]

    def test_folder_and_a_file_inside_it_import_the_file_once(
        self, import_service, storage_manager, acme, collection
    ):
        inner = _store(storage_manager, acme, "docs/a.txt", b"a")

        result = import_service.import_files(
            _ACTOR,
            acme.id,
            collection.collection_id,
            [_folder(acme, "docs/").id, inner.id],
            user=None,
        )

        assert [document.file_name for document in result.documents] == ["a.txt"]
        assert _document_names(collection) == ["a.txt"]

    def test_same_name_with_another_size_is_not_a_duplicate(
        self, import_service, storage_manager, acme, collection
    ):
        resized = _store(storage_manager, acme, "resized.txt", b"new size")
        _existing_document(collection, "resized.txt", b"old")

        result = import_service.import_files(
            _ACTOR, acme.id, collection.collection_id, [resized.id], user=None
        )

        assert [document.file_name for document in result.documents] == ["resized.txt"]
        assert result.skipped == []

    def test_same_file_in_two_folders_is_imported_once(
        self, import_service, storage_manager, acme, collection
    ):
        first = _store(storage_manager, acme, "a/report.txt", b"same")
        second = _store(storage_manager, acme, "b/report.txt", b"same")

        result = import_service.import_files(
            _ACTOR, acme.id, collection.collection_id, [first.id, second.id], user=None
        )

        assert [document.file_name for document in result.documents] == ["report.txt"]
        assert result.skipped == [
            SkippedStorageFile(second.id, "b/report.txt", SkipReason.DUPLICATE)
        ]

    def test_collection_of_another_org_holding_the_same_file_is_not_found_and_not_edited(
        self, import_service, storage_manager, acme, beta, admin_acme
    ):
        foreign = SourceCollection.objects.create(collection_name="theirs", org=beta)
        # A duplicate check that read the other org's collection would skip the
        # file and raise NothingToImportException, naming what that collection
        # holds, before the write could refuse it.
        _existing_document(foreign, "notes.txt", b"notes")
        stored = _store(storage_manager, acme, "notes.txt", b"notes")

        with pytest.raises(CollectionNotFoundException):
            import_service.import_files(
                _ACTOR, acme.id, foreign.collection_id, [stored.id], user=admin_acme
            )

        assert _document_names(foreign) == ["notes.txt"]
        assert not foreign.last_edits.exists()

    @pytest.mark.parametrize("indexed_size", [4, None], ids=["sized", "null-size"])
    def test_index_row_without_an_object_is_not_found(
        self, import_service, acme, collection, indexed_size
    ):
        orphan = _index_only(acme, "orphan.txt", size=indexed_size)

        with pytest.raises(StorageFilesNotFoundException):
            import_service.import_files(
                _ACTOR, acme.id, collection.collection_id, [orphan.id], user=None
            )

        assert _document_names(collection) == []


class TestUnknownIndexSize:
    """Rows written by StorageFileSync.on_copy carry size=NULL; the real size
    must be read from the object store before any screening."""

    @override_settings(MAX_UPLOAD_FILE_SIZE=10)
    def test_null_size_row_that_is_too_large_is_skipped(
        self, import_service, storage_manager, acme, collection
    ):
        good = _store(storage_manager, acme, "good.txt", b"fine")
        copied_big = _store_without_size(storage_manager, acme, "copied/big.txt", b"x" * 11)

        result = import_service.import_files(
            _ACTOR, acme.id, collection.collection_id, [good.id, copied_big.id], user=None
        )

        assert [document.file_name for document in result.documents] == ["good.txt"]
        assert result.skipped == [
            SkippedStorageFile(copied_big.id, "copied/big.txt", SkipReason.TOO_LARGE)
        ]

    def test_null_size_row_that_is_a_duplicate_is_skipped(
        self, import_service, storage_manager, acme, collection
    ):
        copied = _store_without_size(storage_manager, acme, "copied/seen.txt", b"seen")
        _existing_document(collection, "seen.txt", b"seen")

        with pytest.raises(NothingToImportException) as raised:
            import_service.import_files(
                _ACTOR, acme.id, collection.collection_id, [copied.id], user=None
            )

        assert raised.value.skipped == [
            SkippedStorageFile(copied.id, "copied/seen.txt", SkipReason.DUPLICATE)
        ]
        assert _document_names(collection) == ["seen.txt"]

    @override_settings(MAX_UPLOAD_TOTAL_SIZE=10)
    def test_null_size_rows_count_their_real_size_toward_the_total(
        self, import_service, storage_manager, acme, collection
    ):
        rows = [
            _store_without_size(storage_manager, acme, f"copied/file{index}.txt", b"x" * 6)
            for index in range(2)
        ]

        with pytest.raises(StorageImportLimitExceededException):
            import_service.import_files(
                _ACTOR, acme.id, collection.collection_id, [row.id for row in rows], user=None
            )

        assert _document_names(collection) == []


class TestLimits:
    """Rows indexed without bytes in the backend: if the service downloaded
    before checking limits, it would fail with not-found instead."""

    @pytest.mark.parametrize(
        ("limits", "file_count", "file_size"),
        [
            ({"MAX_ARCHIVE_ENTRIES": 2}, 3, 1),
            ({"MAX_UPLOAD_TOTAL_SIZE": 10}, 2, 6),
        ],
        ids=["count", "total-size"],
    )
    def test_limit_is_checked_before_download(
        self, import_service, acme, collection, limits, file_count, file_size
    ):
        rows = [_index_only(acme, f"file{index}.txt", size=file_size) for index in range(file_count)]

        with override_settings(**limits), pytest.raises(StorageImportLimitExceededException):
            import_service.import_files(
                _ACTOR, acme.id, collection.collection_id, [row.id for row in rows], user=None
            )

    @override_settings(MAX_ARCHIVE_ENTRIES=1, MAX_UPLOAD_FILE_SIZE=10)
    def test_supported_files_count_toward_the_limit_even_if_too_large(
        self, import_service, storage_manager, acme, collection
    ):
        good = _store(storage_manager, acme, "good.txt", b"fine")
        big = _store(storage_manager, acme, "big.txt", b"x" * 11)

        with pytest.raises(StorageImportLimitExceededException):
            import_service.import_files(
                _ACTOR, acme.id, collection.collection_id, [good.id, big.id], user=None
            )

    @override_settings(MAX_ARCHIVE_ENTRIES=1)
    def test_unsupported_files_do_not_count_toward_the_limit(
        self, import_service, storage_manager, acme, collection
    ):
        good = _store(storage_manager, acme, "good.txt", b"fine")
        sheet = _store(storage_manager, acme, "sheet.xlsx", b"xl")

        result = import_service.import_files(
            _ACTOR, acme.id, collection.collection_id, [good.id, sheet.id], user=None
        )

        assert [document.file_name for document in result.documents] == ["good.txt"]

    @override_settings(MAX_ARCHIVE_ENTRIES=1)
    def test_folder_expansion_is_capped_at_the_query(self, import_service, acme, collection):
        # Cap is 2 candidates per importable file: 3 unsupported rows exceed it
        # even though none of them would be imported.
        for index in range(3):
            _index_only(acme, f"big-folder/sheet{index}.xlsx", size=1)
        StorageFile.objects.create(
            org=acme, path="big-folder/", name="big-folder", item_type="folder"
        )

        with pytest.raises(StorageImportLimitExceededException):
            import_service.import_files(
                _ACTOR,
                acme.id,
                collection.collection_id,
                [_folder(acme, "big-folder/").id],
                user=None,
            )

    @override_settings(MAX_UPLOAD_TOTAL_SIZE=10)
    def test_running_total_stops_downloads_when_the_index_understates_sizes(
        self, import_service, storage_manager, acme, collection
    ):
        grown = _store(storage_manager, acme, "grown.txt", b"x" * 20)
        StorageFile.objects.filter(id=grown.id).update(size=1)

        with pytest.raises(StorageImportLimitExceededException):
            import_service.import_files(
                _ACTOR, acme.id, collection.collection_id, [grown.id], user=None
            )

        assert _document_names(collection) == []


class TestRecheckAtWriteTime:
    """A download hook changes the collection between the pre-download checks
    and the write, in the same transaction. This proves the duplicate check is
    repeated under the collection lock; it does not exercise two transactions
    actually blocking on that lock."""

    def test_duplicate_added_before_the_write_is_skipped(
        self, acme, collection, entity_permissions
    ):
        def add_same_file_before_write():
            if not DocumentMetadata.objects.filter(file_name="race.txt").exists():
                _existing_document(collection, "race.txt", b"race")

        storage_manager = StorageManager(_BackendWithDownloadHook(add_same_file_before_write))
        raced = _store(storage_manager, acme, "race.txt", b"race")
        calm = _store(storage_manager, acme, "calm.txt", b"calm")

        result = StorageDocumentImportService(
            storage_manager, entity_permissions=entity_permissions
        ).import_files(
            _ACTOR, acme.id, collection.collection_id, [raced.id, calm.id], user=None
        )

        assert [document.file_name for document in result.documents] == ["calm.txt"]
        assert result.skipped == [SkippedStorageFile(raced.id, "race.txt", SkipReason.DUPLICATE)]
        assert _document_names(collection) == ["calm.txt", "race.txt"]

    def test_every_file_duplicated_before_the_write_raises_nothing_to_import_and_records_no_edit(
        self, acme, admin_acme, collection, entity_permissions
    ):
        def add_same_file_before_write():
            if not DocumentMetadata.objects.filter(file_name="race.txt").exists():
                _existing_document(collection, "race.txt", b"race")

        storage_manager = StorageManager(_BackendWithDownloadHook(add_same_file_before_write))
        raced = _store(storage_manager, acme, "race.txt", b"race")

        with pytest.raises(NothingToImportException) as raised:
            StorageDocumentImportService(
                storage_manager, entity_permissions=entity_permissions
            ).import_files(
                _ACTOR, acme.id, collection.collection_id, [raced.id], user=admin_acme
            )

        assert raised.value.skipped == [
            SkippedStorageFile(raced.id, "race.txt", SkipReason.DUPLICATE)
        ]
        assert _document_names(collection) == ["race.txt"]
        assert not collection.last_edits.exists()


class TestAuditLog:
    def test_successful_import_logs_who_where_and_which_files_but_not_their_contents(
        self, import_service, storage_manager, acme, collection, audit_log
    ):
        notes = _store(storage_manager, acme, "reports/notes.txt", b"secret quarterly figures")
        sheet = _store(storage_manager, acme, "reports/sheet.xlsx", b"xl")

        import_service.import_files(
            _ACTOR, acme.id, collection.collection_id, [notes.id, sheet.id], user=None
        )

        [line] = _audit_lines(audit_log)
        assert _ACTOR in line
        assert f"in org {acme.id}" in line
        assert f"collection {collection.collection_id}" in line
        assert f"({notes.id}, 'reports/notes.txt')" in line
        assert "sheet.xlsx" not in line
        assert "secret quarterly figures" not in line

    def test_control_characters_in_a_path_cannot_forge_a_log_line(
        self, import_service, storage_manager, acme, collection, audit_log
    ):
        stored = _store(storage_manager, acme, "odd/a\nforged audit line.txt", b"x")

        import_service.import_files(
            _ACTOR, acme.id, collection.collection_id, [stored.id], user=None
        )

        [line] = _audit_lines(audit_log)
        assert "\n" not in line
