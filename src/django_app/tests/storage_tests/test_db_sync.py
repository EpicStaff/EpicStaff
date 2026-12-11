"""StorageFileSync keeps the StorageFile rows in step with what was written to the store.

Authorship of these rows is pinned through the endpoints in test_storage_authorship.
"""

import pytest
from django.utils import timezone

from tables.models import StorageFile
from tables.services.storage_service.db_sync import StorageFileSync

pytestmark = pytest.mark.django_db


def _rows(org) -> set[tuple[str, str, str]]:
    return set(StorageFile.objects.filter(org=org).values_list("path", "item_type", "parent_path"))


def test_on_upload_writes_the_file_and_its_ancestor_folders(org):
    StorageFileSync.on_upload(org.id, "a/b/file.txt", size=1024)

    assert _rows(org) == {
        ("a/", "folder", ""),
        ("a/b/", "folder", "a/"),
        ("a/b/file.txt", "file", "a/b/"),
    }
    assert StorageFile.objects.get(org=org, path="a/b/file.txt").size == 1024


def test_on_upload_again_keeps_one_row_and_its_known_size(org):
    StorageFileSync.on_upload(org.id, "data.csv", size=512)
    StorageFileSync.on_upload(org.id, "data.csv")

    assert list(StorageFile.objects.filter(org=org).values_list("path", "size")) == [
        ("data.csv", 512)
    ]


def test_on_mkdir_writes_the_folder_and_its_ancestors_once(org):
    StorageFileSync.on_mkdir(org.id, "a/b")
    StorageFileSync.on_mkdir(org.id, "a/b")

    assert _rows(org) == {("a/", "folder", ""), ("a/b/", "folder", "a/")}


@pytest.mark.parametrize(
    ("deleted", "expected_left"),
    [("old.txt", {"docs/a.txt", "docs/b.txt"}), ("docs", {"old.txt"})],
    ids=["exact-path", "folder-prefix"],
)
def test_on_delete_removes_the_path_or_the_folder_beneath_it(org, deleted, expected_left):
    for path in ("old.txt", "docs/a.txt", "docs/b.txt"):
        StorageFile.objects.create(org=org, path=path, name=path.rsplit("/", 1)[-1])

    StorageFileSync.on_delete(org.id, deleted)

    assert set(StorageFile.objects.filter(org=org).values_list("path", flat=True)) == expected_left


def test_on_move_of_a_file_moves_its_row_and_leaves_another_org_alone(org, second_org):
    StorageFile.objects.create(org=org, path="dir/old.txt", name="old.txt", parent_path="dir/")
    StorageFile.objects.create(org=second_org, path="other/new.txt", name="new.txt")

    StorageFileSync.on_move(org.id, "dir/old.txt", "other/new.txt")

    assert set(
        StorageFile.objects.filter(org=org, item_type="file").values_list("path", "parent_path")
    ) == {("other/new.txt", "other/")}
    assert StorageFile.objects.filter(org=second_org, path="other/new.txt").exists()


def test_on_move_of_a_folder_moves_every_child_and_keeps_their_data(org):
    modified = timezone.now()
    StorageFile.objects.create(org=org, path="old/a.txt", name="a.txt", parent_path="old/")
    StorageFile.objects.create(
        org=org,
        path="old/sub/b.txt",
        name="b.txt",
        parent_path="old/sub/",
        size=42,
        s3_modified=modified,
    )

    StorageFileSync.on_move(org.id, "old", "new")

    assert set(StorageFile.objects.filter(org=org).values_list("path", "parent_path")) == {
        ("new/a.txt", "new/"),
        ("new/sub/b.txt", "new/sub/"),
    }
    row = StorageFile.objects.get(org=org, path="new/sub/b.txt")
    assert (row.size, row.s3_modified) == (42, modified)


def test_on_move_of_a_folder_into_an_existing_folder_does_not_collide(org):
    StorageFile.objects.create(org=org, path="archive/", name="archive", item_type="folder")
    StorageFile.objects.create(org=org, path="docs/", name="docs", item_type="folder", parent_path="")
    StorageFile.objects.create(org=org, path="docs/a.txt", name="a.txt", parent_path="docs/")

    StorageFileSync.on_move(org.id, "docs", "archive/docs/")

    assert set(StorageFile.objects.filter(org=org).values_list("path", "item_type")) == {
        ("archive/", "folder"),
        ("archive/docs/", "folder"),
        ("archive/docs/a.txt", "file"),
    }


def test_on_move_of_a_folder_to_a_deduplicated_name_renames_the_folder_row(org):
    StorageFile.objects.create(org=org, path="docs/", name="docs", item_type="folder")
    StorageFile.objects.create(org=org, path="docs/a.txt", name="a.txt", parent_path="docs/")

    StorageFileSync.on_move(org.id, "docs", "archive/docs (1)/")

    assert StorageFile.objects.get(org=org, path="archive/docs (1)/").name == "docs (1)"
