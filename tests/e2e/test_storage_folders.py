"""Org storage folders: create, move, rename, copy, delete into the storage bin, restore.

Every test works in folders of its own (unique names) in the bootstrap organization, as the
test user's API key, and checks each step on the server through the list and download
endpoints. What the code defines:

- `mkdir` makes a folder (201) and refuses an existing path (409).
- `move` puts the entry INSIDE the destination folder under a free name; a name that is taken
  there gets a "#2" suffix; a destination inside the source is refused (400).
- `rename` takes the exact new path; folder children follow; a taken destination is refused
  (400, error on `to`).
- `copy` leaves the source and adds a copy in the destination folder.
- `delete` binned entries are listed by `recycle-bin/`; `recycle-bin/restore/` brings an entry
  back at its path, or under the next free "#N" name when a live item took the path meanwhile
  (never a 409), and a deleted folder comes back whole.
"""

import pytest

from helpers.api import ApiClient, assert_error
from helpers.bootstrap import unique_suffix
from helpers.storage_files import bin_entry, delete, download, listing, make_folder, restore, upload

CONTENT = b"folder test content\n"


@pytest.fixture
def folder_name() -> str:
    return f"e2e-folders-{unique_suffix()}"


def test_mkdir_creates_an_empty_folder_and_refuses_an_existing_path(
    user_client: ApiClient, folder_name: str
) -> None:
    created = user_client.post("/api/storage/mkdir/", json={"path": folder_name}, expect=201).json()
    assert created == {"path": folder_name, "created": True}

    entry = listing(user_client)[folder_name]
    assert entry["type"] == "folder"
    assert entry["is_empty"] is True

    user_client.post("/api/storage/mkdir/", json={"path": folder_name}, expect=409)


def test_nested_folder_makes_the_parent_non_empty(user_client: ApiClient, folder_name: str) -> None:
    make_folder(user_client, folder_name)
    make_folder(user_client, f"{folder_name}/inner")

    assert listing(user_client, folder_name)["inner"]["type"] == "folder"
    assert listing(user_client)[folder_name]["is_empty"] is False


def test_move_puts_a_file_into_another_folder(user_client: ApiClient, folder_name: str) -> None:
    source, destination = f"{folder_name}-src", f"{folder_name}-dst"
    make_folder(user_client, destination)
    upload(user_client, source, "moved.txt", CONTENT)

    moved = user_client.post(
        "/api/storage/move/", json={"from_path": f"{source}/moved.txt", "to_path": destination}
    ).json()

    assert moved == {
        "from": f"{source}/moved.txt",
        "to": destination,
        "success": True,
        "recycle_bin_purged": [],
    }
    assert "moved.txt" not in listing(user_client, source)
    assert "moved.txt" in listing(user_client, destination)
    assert download(user_client, f"{destination}/moved.txt") == CONTENT


def test_move_onto_a_taken_name_gets_a_numbered_name(user_client: ApiClient, folder_name: str) -> None:
    source, destination = f"{folder_name}-src", f"{folder_name}-dst"
    upload(user_client, destination, "same.txt", b"already there\n")
    upload(user_client, source, "same.txt", CONTENT)

    user_client.post("/api/storage/move/", json={"from_path": f"{source}/same.txt", "to_path": destination})

    names = set(listing(user_client, destination))
    assert "same.txt" in names
    [moved_name] = names - {"same.txt"}
    assert download(user_client, f"{destination}/{moved_name}") == CONTENT
    assert download(user_client, f"{destination}/same.txt") == b"already there\n"


def test_move_into_itself_is_refused(user_client: ApiClient, folder_name: str) -> None:
    make_folder(user_client, f"{folder_name}/inner")

    response = user_client.post(
        "/api/storage/move/", json={"from_path": folder_name, "to_path": f"{folder_name}/inner"}, expect=None
    )

    assert_error(response, 400, "invalid")
    assert "inner" in listing(user_client, folder_name)


def test_renaming_a_folder_moves_its_children(user_client: ApiClient, folder_name: str) -> None:
    renamed = f"{folder_name}-renamed"
    upload(user_client, folder_name, "child.txt", CONTENT)
    upload(user_client, f"{folder_name}/deeper", "grandchild.txt", CONTENT)

    result = user_client.post("/api/storage/rename/", json={"from_path": folder_name, "to_path": renamed}).json()

    assert result == {"from": folder_name, "to": renamed, "success": True}
    assert folder_name not in listing(user_client)
    assert set(listing(user_client, renamed)) == {"child.txt", "deeper"}
    assert download(user_client, f"{renamed}/child.txt") == CONTENT
    assert download(user_client, f"{renamed}/deeper/grandchild.txt") == CONTENT
    info = user_client.get("/api/storage/info/", params={"path": f"{renamed}/child.txt"}).json()
    assert info["path"] == f"{renamed}/child.txt"


def test_rename_onto_an_existing_path_is_refused(user_client: ApiClient, folder_name: str) -> None:
    upload(user_client, folder_name, "first.txt", CONTENT)
    upload(user_client, folder_name, "second.txt", b"other\n")

    response = user_client.post(
        "/api/storage/rename/",
        json={"from_path": f"{folder_name}/first.txt", "to_path": f"{folder_name}/second.txt"},
        expect=None,
    )

    assert_error(response, 400, "invalid")
    assert download(user_client, f"{folder_name}/second.txt") == b"other\n"
    assert download(user_client, f"{folder_name}/first.txt") == CONTENT


def test_copy_keeps_the_source_and_adds_a_copy(user_client: ApiClient, folder_name: str) -> None:
    source, destination = f"{folder_name}-src", f"{folder_name}-dst"
    make_folder(user_client, destination)
    upload(user_client, source, "original.txt", CONTENT)

    copied = user_client.post(
        "/api/storage/copy/", json={"from_path": f"{source}/original.txt", "to_path": destination}
    ).json()

    assert copied["success"] is True
    assert download(user_client, f"{source}/original.txt") == CONTENT
    assert download(user_client, f"{destination}/original.txt") == CONTENT


def test_deleted_file_is_binned_and_restored_at_its_path(user_client: ApiClient, folder_name: str) -> None:
    path = f"{folder_name}/gone.txt"
    upload(user_client, folder_name, "gone.txt", CONTENT)

    delete(user_client, path)

    assert "gone.txt" not in listing(user_client, folder_name)
    entry = bin_entry(user_client, path)
    assert entry is not None
    assert entry["item_type"] == "file"

    restored = restore(user_client, entry["id"])

    assert restored["failed"] == []
    [restored_entry] = restored["restored"]
    assert restored_entry["name"] == path
    assert restored_entry["renamed_from"] is None
    assert download(user_client, path) == CONTENT
    assert bin_entry(user_client, path) is None


def test_restore_into_a_taken_path_gets_a_numbered_name(user_client: ApiClient, folder_name: str) -> None:
    path = f"{folder_name}/clash.txt"
    upload(user_client, folder_name, "clash.txt", CONTENT)
    delete(user_client, path)
    upload(user_client, folder_name, "clash.txt", b"the newcomer\n")
    entry = bin_entry(user_client, path)
    assert entry is not None

    [restored_entry] = restore(user_client, entry["id"])["restored"]

    assert restored_entry["renamed_from"] == path
    assert restored_entry["name"] != path
    assert download(user_client, path) == b"the newcomer\n"
    assert download(user_client, restored_entry["name"]) == CONTENT


def test_deleted_folder_is_restored_with_its_files(user_client: ApiClient, folder_name: str) -> None:
    upload(user_client, folder_name, "inside.txt", CONTENT)
    folder_path = f"{folder_name}/"

    delete(user_client, folder_name)

    assert folder_name not in listing(user_client)
    entry = bin_entry(user_client, folder_path)
    assert entry is not None
    assert entry["item_type"] == "folder"

    assert restore(user_client, entry["id"])["failed"] == []

    assert listing(user_client)[folder_name]["type"] == "folder"
    assert download(user_client, f"{folder_name}/inside.txt") == CONTENT
