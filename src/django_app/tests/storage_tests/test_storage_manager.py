import pytest
from django.utils import timezone

from tables.models import StorageFile
from tables.services.storage_service.dataclasses import FileInfo, FolderInfo
from tables.services.storage_service.manager import StorageManager
from tests.entity_permission_fixtures import unrestricted_storage_access
from tests.storage_tests.in_memory_backend import seed_file
from tests.storage_tests.storage_writes import store_object

# Four segments within the 255-byte limit, 1000 characters in all: the longest path a file may take.
LONGEST_FILE_PATH = "/".join(["x" * 250, "x" * 249, "x" * 249, "x" * 249])
# A legal folder, but "<folder>/a.txt" is five characters past the row limit.
FOLDER_TOO_DEEP_FOR_A_TXT = "/".join(["x" * 250, "x" * 249, "x" * 249, "x" * 248])
# "<folder>/a.txt" is exactly 1000 characters.
FOLDER_EXACTLY_FITTING_A_TXT = "/".join(["x" * 250, "x" * 249, "x" * 249, "x" * 243])


@pytest.fixture
def manager(fake_backend):
    return StorageManager(fake_backend)


def _keys(backend, org):
    return sorted(key.removeprefix(f"org_{org.id}/") for key in backend.list_all_keys(f"org_{org.id}"))


def _rows(org):
    return dict(StorageFile.objects.filter(org=org).values_list("path", "item_type"))


@pytest.mark.django_db
class TestDestinationNameValidation:
    """A write may not create an entry at a name storage or the index can't hold; a refused
    write leaves both the object store and the rows as they were."""

    @pytest.mark.parametrize(
        "write",
        [
            lambda manager, org_id: manager.mkdir(org_id, ""),
            lambda manager, org_id: manager.rename(org_id, "a.txt", "/"),
            lambda manager, org_id: manager.move(org_id, "a.txt", "d" * 256),
            # The folder marker makes the row one character longer than its path.
            lambda manager, org_id: manager.rename(org_id, "docs", LONGEST_FILE_PATH),
            lambda manager, org_id: manager.move(org_id, "a.txt", FOLDER_TOO_DEEP_FOR_A_TXT),
            lambda manager, org_id: manager.copy(org_id, "a.txt", FOLDER_TOO_DEEP_FOR_A_TXT, access=unrestricted_storage_access(org_id)),
        ],
        ids=[
            "mkdir-blank",
            "rename-to-root",
            "move-over-long-segment",
            "rename-folder-to-longest-file-path",
            "move-past-row-limit",
            "copy-past-row-limit",
        ],
    )
    def test_a_refused_write_changes_nothing(self, manager, fake_backend, org, write):
        store_object(fake_backend, org.id, "a.txt", b"x")
        manager.mkdir(org.id, "docs")
        manager.mkdir(org.id, FOLDER_TOO_DEEP_FOR_A_TXT)
        keys_before, rows_before = _keys(fake_backend, org), _rows(org)

        with pytest.raises(ValueError):
            write(manager, org.id)

        assert _keys(fake_backend, org) == keys_before
        assert _rows(org) == rows_before

    def test_copy_to_another_org_rejects_a_control_character_in_the_destination_name(
        self, manager, fake_backend, org, org_user, second_org
    ):
        store_object(fake_backend, org.id, "a.txt", b"x")

        with pytest.raises(ValueError):
            manager.copy_cross_org(org.id, "a.txt", second_org.id, "inbox\x07", user=org_user.user)

        assert _keys(fake_backend, second_org) == []
        assert _rows(second_org) == {}

    @pytest.mark.parametrize(
        ("write", "expected_path"),
        [
            (lambda manager, org_id: manager.move(org_id, "src/a.txt", ""), "a.txt"),
            (lambda manager, org_id: manager.rename(org_id, "src/a.txt", LONGEST_FILE_PATH), LONGEST_FILE_PATH),
            (
                lambda manager, org_id: manager.move(org_id, "src/a.txt", FOLDER_EXACTLY_FITTING_A_TXT),
                f"{FOLDER_EXACTLY_FITTING_A_TXT}/a.txt",
            ),
        ],
        ids=["move-into-root", "rename-to-longest-file-path", "move-exactly-fitting"],
    )
    def test_a_write_at_the_limit_lands(self, manager, fake_backend, org, write, expected_path):
        store_object(fake_backend, org.id, "src/a.txt", b"x")
        manager.mkdir(org.id, FOLDER_EXACTLY_FITTING_A_TXT)

        write(manager, org.id)

        assert _rows(org)[expected_path] == "file"
        assert fake_backend.download(f"org_{org.id}/{expected_path}") == b"x"


@pytest.mark.django_db
class TestReads:
    """What the file browser reads: rows of the org, folders first then case-insensitive by name,
    each carrying its row id."""

    @pytest.fixture
    def rows(self, org, second_org):
        modified = timezone.now()
        StorageFile.objects.bulk_create(
            [
                StorageFile(org=org, path="alpha/", name="alpha", item_type="folder", parent_path=""),
                StorageFile(org=org, path="Beta/", name="Beta", item_type="folder", parent_path=""),
                StorageFile(
                    org=org, path="Beta/inner.txt", name="inner.txt", item_type="file",
                    parent_path="Beta/", size=7, s3_modified=modified,
                ),
                StorageFile(
                    org=org, path="b.txt", name="b.txt", item_type="file",
                    parent_path="", size=42, s3_modified=modified,
                ),
                StorageFile(
                    org=org, path="Zeta.txt", name="Zeta.txt", item_type="file", parent_path="", size=1,
                ),
                StorageFile(
                    org=second_org, path="theirs.txt", name="theirs.txt", item_type="file", parent_path="",
                ),
            ]
        )
        return {row.path: row.id for row in StorageFile.objects.filter(org=org)}

    def test_list_returns_the_direct_children_in_browser_order(self, manager, org, rows):
        items = manager.list_(org.id, "", access=unrestricted_storage_access(org.id))

        assert [(item.id, item.name, item.type, item.size, item.is_empty) for item in items] == [
            (rows["alpha/"], "alpha", "folder", 0, True),
            (rows["Beta/"], "Beta", "folder", 0, False),
            (rows["b.txt"], "b.txt", "file", 42, False),
            (rows["Zeta.txt"], "Zeta.txt", "file", 1, False),
        ]
        assert items[0].modified is None
        assert [item.name for item in manager.list_(org.id, "Beta", access=unrestricted_storage_access(org.id))] == ["inner.txt"]

    def test_tree_nests_the_rows_in_browser_order(self, manager, org, rows):
        root, truncated = manager.list_tree(org.id, "", access=unrestricted_storage_access(org.id))

        assert truncated is False
        assert root.id is None
        assert [(child.id, child.name, child.type) for child in root.children] == [
            (rows["alpha/"], "alpha", "folder"),
            (rows["Beta/"], "Beta", "folder"),
            (rows["b.txt"], "b.txt", "file"),
            (rows["Zeta.txt"], "Zeta.txt", "file"),
        ]
        assert [(leaf.id, leaf.path) for leaf in root.children[1].children] == [
            (rows["Beta/inner.txt"], "Beta/inner.txt")
        ]

    @pytest.mark.parametrize(
        ("path", "info_type", "expected_path"),
        [("Beta/inner.txt", FileInfo, "Beta/inner.txt"), ("Beta", FolderInfo, "Beta/")],
        ids=["file", "folder"],
    )
    def test_info_returns_the_row(self, manager, org, rows, path, info_type, expected_path):
        result = manager.info(org.id, path)

        assert isinstance(result, info_type)
        assert (result.id, result.path) == (rows[expected_path], expected_path)

    def test_search_matches_only_this_orgs_files_by_name(self, manager, org, rows):
        results, total = manager.search(org.id, q="T", access=unrestricted_storage_access(org.id))

        assert total == 3
        assert {(result["id"], result["path"]) for result in results} == {
            (rows["Beta/inner.txt"], "Beta/inner.txt"),
            (rows["Zeta.txt"], "Zeta.txt"),
            (rows["b.txt"], "b.txt"),
        }


@pytest.mark.django_db
class TestObjectSize:
    def test_returns_the_backend_size_even_when_the_index_has_none(self, manager, fake_backend, org):
        seed_file(fake_backend, org.id, "copied/report.txt", b"twelve bytes")
        StorageFile.objects.filter(org=org, path="copied/report.txt").update(size=None)

        assert manager.object_size(org.id, "copied/report.txt") == 12

    @pytest.mark.parametrize(
        "path", ["nowhere.txt", "shared/report.txt", "docs"], ids=["missing", "another-orgs", "folder"]
    )
    def test_anything_but_an_own_file_is_not_found(self, manager, fake_backend, org, second_org, path):
        seed_file(fake_backend, second_org.id, "shared/report.txt", b"theirs")
        seed_file(fake_backend, org.id, "docs/a.txt", b"a")

        with pytest.raises(FileNotFoundError):
            manager.object_size(org.id, path)
