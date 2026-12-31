"""An entry with a control character in its name stays operable as itself.

`check_new_name` blocks new entries; `sanitize_storage_path` (traversal-only)
is unchanged, so an old name still resolves for download/delete/restore/
rename-to-clean. Creating something new at a path holding such a name is refused.
"""

import pytest

from src.shared.epicstaff_storage.path_safety import sanitize_storage_path
from tables.models import StorageFile
from tables.services.storage_service.manager import StorageManager
from tables.services.storage_service.path_utils import check_new_name, storage_key, trash_storage_key
from tables.services.storage_service.recycle_bin import StorageRecycleBinService
from tests.entity_permission_fixtures import unrestricted_storage_access
from tests.storage_tests.storage_writes import store_object

LEGACY_NAME = "quarterly\x07report.txt"
LEGACY_PATH = f"docs/{LEGACY_NAME}"
LEGACY_FOLDER = "in\x07box"


@pytest.fixture
def manager(fake_backend):
    return StorageManager(fake_backend)


@pytest.fixture
def recycle_bin(manager):
    return StorageRecycleBinService(manager)


def _seed_legacy_file(manager, fake_backend, org, content=b"legacy"):
    """Store a file under a name the manager would now refuse to create."""
    manager.mkdir(org.id, "docs")
    store_object(fake_backend, org.id, LEGACY_PATH, content)


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("a\nb.txt", id="newline"),
        pytest.param("a\x7fb.txt", id="delete"),
        pytest.param("docs/a\nb/c.txt", id="inside-a-folder-segment"),
    ],
)
def test_a_control_character_still_resolves_but_is_refused_for_a_new_entry(path):
    assert sanitize_storage_path(path, allow_empty=True, allow_leading_slash=True) == path
    with pytest.raises(ValueError, match="control character"):
        check_new_name(path)


@pytest.mark.django_db
class TestLegacyEntriesStayOperable:
    def test_downloading_it_returns_its_bytes(self, manager, fake_backend, org):
        _seed_legacy_file(manager, fake_backend, org, b"legacy bytes")

        assert manager.download(org.id, LEGACY_PATH).content == b"legacy bytes"

    def test_deleting_and_restoring_it_round_trips_through_the_recycle_bin(
        self, manager, fake_backend, recycle_bin, org, org_user
    ):
        _seed_legacy_file(manager, fake_backend, org)
        row_id = StorageFile.objects.get(org=org, path=LEGACY_PATH).pk

        batch = manager.delete(org.id, LEGACY_PATH, user=org_user.user)

        assert not fake_backend.exists(storage_key(org.id, LEGACY_PATH))
        assert fake_backend.download(trash_storage_key(org.id, batch, LEGACY_PATH)) == b"legacy"
        assert StorageFile.deleted_objects.filter(org=org, path=LEGACY_PATH).exists()

        result = recycle_bin.restore(org.id, row_id)

        assert (result.object.path, result.renamed_from) == (LEGACY_PATH, None)
        assert fake_backend.download(storage_key(org.id, LEGACY_PATH)) == b"legacy"
        assert not fake_backend.exists(trash_storage_key(org.id, batch, LEGACY_PATH))
        assert StorageFile.objects.get(org=org, path=LEGACY_PATH).active is True

    def test_deleting_a_legacy_folder_takes_its_contents(self, manager, fake_backend, org, org_user):
        store_object(fake_backend, org.id, f"{LEGACY_FOLDER}/a.txt", b"a")

        batch = manager.delete(org.id, LEGACY_FOLDER, user=org_user.user)

        assert fake_backend.download(trash_storage_key(org.id, batch, f"{LEGACY_FOLDER}/a.txt")) == b"a"
        assert StorageFile.objects.filter(org=org, path__startswith=LEGACY_FOLDER).count() == 0

    def test_renaming_it_to_a_clean_name_cleans_it_up(self, manager, fake_backend, org, org_user):
        _seed_legacy_file(manager, fake_backend, org)

        manager.rename(org.id, LEGACY_PATH, "docs/report.txt", user=org_user.user)

        assert fake_backend.download(storage_key(org.id, "docs/report.txt")) == b"legacy"
        assert not StorageFile.objects.filter(org=org, path=LEGACY_PATH).exists()

    def test_renaming_it_to_another_control_character_name_is_refused(
        self, manager, fake_backend, org, org_user
    ):
        _seed_legacy_file(manager, fake_backend, org)

        with pytest.raises(ValueError, match="control character"):
            manager.rename(org.id, LEGACY_PATH, "docs/still\x07bad.txt", user=org_user.user)

        assert fake_backend.download(storage_key(org.id, LEGACY_PATH)) == b"legacy"
        assert StorageFile.objects.filter(org=org, path=LEGACY_PATH).exists()

    def test_renaming_a_legacy_folder_to_a_clean_name_makes_its_contents_operable(
        self, manager, fake_backend, org, org_user
    ):
        store_object(fake_backend, org.id, f"{LEGACY_FOLDER}/kept.txt", b"kept")

        manager.rename(org.id, LEGACY_FOLDER, "clean_box", user=org_user.user)

        assert manager.download(org.id, "clean_box/kept.txt").content == b"kept"
        assert not StorageFile.objects.filter(org=org, path__startswith=LEGACY_FOLDER).exists()

        manager.mkdir(org.id, "clean_box/sub", user=org_user.user)

        assert StorageFile.objects.filter(org=org, path="clean_box/sub/", item_type="folder").exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("operation", "source", "destination", "would_create"),
    [
        pytest.param("move", "clean.txt", LEGACY_FOLDER, f"{LEGACY_FOLDER}/clean.txt", id="move-into-legacy-folder"),
        pytest.param("copy", "clean.txt", LEGACY_FOLDER, f"{LEGACY_FOLDER}/clean.txt", id="copy-into-legacy-folder"),
        pytest.param("move", LEGACY_PATH, "clean", f"clean/{LEGACY_NAME}", id="move-legacy-named-file"),
        pytest.param("copy", LEGACY_PATH, "clean", f"clean/{LEGACY_NAME}", id="copy-legacy-named-file"),
    ],
)
def test_a_write_that_would_create_a_control_character_path_is_refused(
    manager, fake_backend, org, org_user, operation, source, destination, would_create
):
    """Accepted limitation: a destination path is judged whole, so a legacy name in it refuses the write."""
    store_object(fake_backend, org.id, f"{LEGACY_FOLDER}/kept.txt", b"kept")
    store_object(fake_backend, org.id, source, b"source")

    # A copy reads the source on the caller's behalf, so it takes the caller's storage access.
    extra = {"access": unrestricted_storage_access(org.id)} if operation == "copy" else {}

    with pytest.raises(ValueError, match="control character"):
        getattr(manager, operation)(org.id, source, destination, user=org_user.user, **extra)

    assert StorageFile.objects.filter(org=org, path=source).exists()
    assert not StorageFile.objects.filter(org=org, path=would_create).exists()


@pytest.mark.django_db
def test_a_control_character_in_a_middle_segment_of_a_new_folder_is_refused(
    manager, org, org_user
):
    with pytest.raises(ValueError, match="control character"):
        manager.mkdir(org.id, "clean/also\x07bad/leaf", user=org_user.user)

    assert not StorageFile.objects.filter(org=org, path__startswith="clean/").exists()
