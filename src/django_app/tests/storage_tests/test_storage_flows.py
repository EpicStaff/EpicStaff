"""
Regression flow tests for StorageManager backed by a real InMemoryStorageBackend,
real StorageFileSync, and a real DB.

Kept in its own module: test_storage_manager.py applies a module-wide autouse
patch that mocks StorageFileSync, which would defeat these tests.
"""

import io
import os
import zipfile
from unittest.mock import patch

import pytest

from tables.exceptions import RangeNotSatisfiable
from tables.models import StorageFile
from tables.services.storage_service.manager import StorageManager
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend, seed_file
from tests.entity_permission_fixtures import unrestricted_storage_access


pytestmark = pytest.mark.django_db


@pytest.fixture
def manager():
    return StorageManager(InMemoryStorageBackend(organization_prefix=""))


class TestMoveFlows:
    def test_move_file_into_folder_creates_row_at_nested_path(
        self, manager, org, org_user
    ):
        manager.mkdir(org.id, "archive")
        seed_file(manager._backend, org.id, "report.txt", b"data")

        manager.move(org.id, "report.txt", "archive")

        row = StorageFile.objects.get(org=org, path="archive/report.txt")
        assert row.name == "report.txt"
        assert not StorageFile.objects.filter(org=org, path="report.txt").exists()

    def test_move_file_into_folder_with_name_collision_dedupes(
        self, manager, org, org_user
    ):
        manager.mkdir(org.id, "archive")
        seed_file(manager._backend, org.id, "archive/report.txt", b"existing")
        seed_file(manager._backend, org.id, "report.txt", b"incoming")

        manager.move(org.id, "report.txt", "archive")

        assert StorageFile.objects.filter(
            org=org, path="archive/report (1).txt"
        ).exists()
        assert StorageFile.objects.filter(org=org, path="archive/report.txt").exists()

    def test_move_folder_into_folder_creates_nested_rows_and_keeps_target(
        self, manager, org, org_user
    ):
        manager.mkdir(org.id, "archive")
        manager.mkdir(org.id, "docs")
        seed_file(manager._backend, org.id, "docs/a.txt", b"a")

        manager.move(org.id, "docs", "archive")

        assert StorageFile.objects.filter(org=org, path="archive/docs/").exists()
        assert StorageFile.objects.filter(org=org, path="archive/docs/a.txt").exists()
        assert StorageFile.objects.filter(org=org, path="archive/").exists()

    def test_move_folder_into_folder_with_name_collision_dedupes(
        self, manager, org, org_user
    ):
        manager.mkdir(org.id, "archive/docs")
        manager.mkdir(org.id, "docs")
        seed_file(manager._backend, org.id, "docs/a.txt", b"a")

        manager.move(org.id, "docs", "archive")

        assert StorageFile.objects.filter(org=org, path="archive/docs (1)/").exists()
        assert StorageFile.objects.filter(
            org=org, path="archive/docs (1)/a.txt"
        ).exists()
        assert StorageFile.objects.filter(org=org, path="archive/docs/").exists()


class TestCopyFlow:
    def test_copy_folder_creates_db_rows_visible_via_list_and_tree(
        self, manager, org, org_user
    ):
        manager.mkdir(org.id, "docs")
        seed_file(manager._backend, org.id, "docs/a.txt", b"a")

        manager.copy(org.id, "docs", "", access=unrestricted_storage_access(org.id))

        assert StorageFile.objects.filter(org=org, path="docs (1)/").exists()
        assert StorageFile.objects.filter(org=org, path="docs (1)/a.txt").exists()

        items = manager.list_(org.id, "", access=unrestricted_storage_access(org.id))
        assert "docs (1)" in {item.name for item in items}

        root, _ = manager.list_tree(org.id, "docs (1)", access=unrestricted_storage_access(org.id))
        assert root.children[0].name == "a.txt"


class TestRenameFlow:
    def test_rename_onto_existing_path_raises_and_leaves_db_unchanged(
        self, manager, org, org_user
    ):
        seed_file(manager._backend, org.id, "a.txt", b"a")
        seed_file(manager._backend, org.id, "b.txt", b"b")

        with pytest.raises(FileExistsError):
            manager.rename(org.id, "a.txt", "b.txt")

        assert StorageFile.objects.filter(org=org, path="a.txt").exists()
        assert StorageFile.objects.filter(org=org, path="b.txt").exists()


class TestDownloadFlow:
    def test_download_without_db_row_raises_file_not_found(
        self, manager, org, org_user
    ):
        manager._backend.put_bytes(f"org_{org.id}/stray.txt", b"stray")

        with pytest.raises(FileNotFoundError):
            manager.download(org.id, "stray.txt")

    def test_download_returns_the_whole_object(self, manager, org, org_user):
        seed_file(manager._backend, org.id, "known.txt", b"known content")

        assert manager.download(org.id, "known.txt").content == b"known content"

    @pytest.mark.parametrize(
        ("range_header", "content", "content_range"),
        [
            (None, b"known content", None),
            ("bytes=0-4", b"known", "bytes 0-4/13"),
            ("bytes=6-999", b"content", "bytes 6-12/13"),
            # unsupported ranges (here a suffix and a huge number) get the whole file
            ("bytes=-5", b"known content", None),
            ("bytes=" + "9" * 5000 + "-", b"known content", None),
        ],
    )
    def test_open_download_streams_only_the_requested_part(
        self, manager, org, org_user, range_header, content, content_range
    ):
        seed_file(manager._backend, org.id, "known.txt", b"known content")

        stream = manager.open_download(org.id, "known.txt", range_header)

        assert b"".join(stream.chunks) == content
        assert stream.content_length == len(content)
        assert stream.content_range == content_range

    def test_open_download_follows_the_object_not_a_stale_row_size(
        self, manager, org, org_user
    ):
        seed_file(manager._backend, org.id, "known.txt", b"short")
        # An agent write replaces the object without touching the row's size.
        manager._backend.put_bytes(f"org_{org.id}/known.txt", b"much longer content")

        stream = manager.open_download(org.id, "known.txt", "bytes=0-")

        assert b"".join(stream.chunks) == b"much longer content"
        assert stream.content_length == 19
        assert stream.content_range == "bytes 0-18/19"

    def test_open_download_without_db_row_raises_file_not_found(
        self, manager, org, org_user
    ):
        manager._backend.put_bytes(f"org_{org.id}/stray.txt", b"stray")

        with pytest.raises(FileNotFoundError):
            manager.open_download(org.id, "stray.txt")

    def test_open_download_of_another_org_file_raises_file_not_found(
        self, manager, org, org_user, second_org
    ):
        seed_file(manager._backend, org.id, "known.txt", b"known content")

        with pytest.raises(FileNotFoundError):
            manager.open_download(second_org.id, "known.txt", "bytes=0-4")

    def test_open_download_past_the_end_raises_range_not_satisfiable(
        self, manager, org, org_user
    ):
        seed_file(manager._backend, org.id, "known.txt", b"known content")

        with pytest.raises(RangeNotSatisfiable):
            manager.open_download(org.id, "known.txt", "bytes=99-")


def _zip_names(chunks) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(b"".join(chunks))) as archive:
        return archive.namelist()


class TestDownloadZipFlow:
    def test_zip_of_single_folder_has_folder_name_and_relative_entries(
        self, manager, org, org_user
    ):
        manager.mkdir(org.id, "folder")
        seed_file(manager._backend, org.id, "folder/tracked.txt", b"tracked")
        manager._backend.put_bytes(f"org_{org.id}/folder/stray.txt", b"untracked")

        zip_filename, chunks, _ = manager.download_zip(
            org.id, ["folder"], access=unrestricted_storage_access(org.id)
        )
        names = _zip_names(chunks)

        assert zip_filename == "folder.zip"
        assert "tracked.txt" in names
        assert "folder/tracked.txt" not in names
        assert "stray.txt" not in names

    def test_zip_of_single_file_has_file_name_and_bare_entry(
        self, manager, org, org_user
    ):
        seed_file(manager._backend, org.id, "report.txt", b"payload")

        zip_filename, chunks, _ = manager.download_zip(
            org.id, ["report.txt"], access=unrestricted_storage_access(org.id)
        )
        names = _zip_names(chunks)

        assert zip_filename == "report.txt.zip"
        assert names == ["report.txt"]

    def test_zip_of_multiple_paths_keeps_full_paths_and_download_zip_name(
        self, manager, org, org_user
    ):
        manager.mkdir(org.id, "folder")
        seed_file(manager._backend, org.id, "folder/tracked.txt", b"tracked")
        seed_file(manager._backend, org.id, "report.txt", b"payload")

        zip_filename, chunks, _ = manager.download_zip(
            org.id, ["folder", "report.txt"], access=unrestricted_storage_access(org.id)
        )
        names = _zip_names(chunks)

        assert zip_filename == "download.zip"
        assert {"folder/tracked.txt", "report.txt"} <= set(names)

    def test_zip_raises_file_not_found_for_unknown_path(self, manager, org, org_user):
        with pytest.raises(FileNotFoundError):
            manager.download_zip(org.id, ["unknown/path"], access=unrestricted_storage_access(org.id))


def _zip_contents(chunks) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(b"".join(chunks))) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


class TestDownloadZipDeduplication:
    @pytest.mark.parametrize(
        "paths",
        [
            ["folder", "folder"],
            ["folder", "folder/sub"],
            ["folder", "folder/a.txt"],
            ["folder/sub", "folder", "folder/a.txt"],
        ],
        ids=["repeated", "nested-folder", "nested-file", "nested-before-parent"],
    )
    def test_each_file_appears_once_in_the_zip(self, manager, org, org_user, paths):
        manager.mkdir(org.id, "folder")
        manager.mkdir(org.id, "folder/sub")
        seed_file(manager._backend, org.id, "folder/a.txt", b"A")
        seed_file(manager._backend, org.id, "folder/sub/b.txt", b"B")

        _, chunks, _ = manager.download_zip(org.id, paths, access=unrestricted_storage_access(org.id))
        with zipfile.ZipFile(io.BytesIO(b"".join(chunks))) as archive:
            names = archive.namelist()
            contents = {name: archive.read(name) for name in names if not name.endswith("/")}

        assert len(names) == len(set(names))
        assert sorted(contents.values()) == [b"A", b"B"]


class TestDownloadZipStreaming:
    def test_zip_is_streamed_without_reading_whole_objects(self, manager, org, org_user):
        payload = os.urandom(3 * 1024 * 1024)
        seed_file(manager._backend, org.id, "big.bin", payload)

        with patch.object(
            manager._backend, "download", side_effect=AssertionError("whole-object read")
        ):
            _, chunks, _ = manager.download_zip(org.id, ["big.bin"], access=unrestricted_storage_access(org.id))
            pieces = list(chunks)

        assert len(pieces) > 1
        assert _zip_contents(pieces) == {"big.bin": payload}

    def test_too_many_files_is_refused_before_any_storage_read(
        self, manager, org, org_user, settings
    ):
        settings.MAX_ARCHIVE_ENTRIES = 2
        manager.mkdir(org.id, "folder")
        for name in ("a.txt", "b.txt", "c.txt"):
            seed_file(manager._backend, org.id, f"folder/{name}", b"x")

        with (
            patch.object(manager._backend, "download") as download,
            patch.object(manager._backend, "iter_object") as iter_object,
        ):
            with pytest.raises(ValueError):
                _, chunks, _ = manager.download_zip(org.id, ["folder"], access=unrestricted_storage_access(org.id))
                list(chunks)

        download.assert_not_called()
        iter_object.assert_not_called()
