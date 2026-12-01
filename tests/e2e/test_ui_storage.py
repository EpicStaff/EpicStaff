"""Browser journeys for storage: a file's life in the file tree, and restoring one from the bin.

The tree has no table rows: a file or folder is found by the button carrying its name, and its
menu opens on a right click (the row's own menu button shows only on hover). Every step is
checked on the server through the API.
"""

from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.polling import poll
from helpers.ui import restore_from_recycle_bin

pytestmark = pytest.mark.ui

STORAGE_PATH = "/storage/files"
STORAGE_BIN_PATH = "/recycle-bin/files"
SAVE_TIMEOUT_SECONDS = 30


def names_in_folder(client: ApiClient, folder: str) -> set[str]:
    listing = client.get("/api/storage/list/", params={"path": folder}, expect=(200, 404))
    return {item["name"] for item in listing.json().get("items", [])} if listing.status_code == 200 else set()


def wait_for_names(client: ApiClient, folder: str, until, describe: str) -> set[str]:
    return poll(lambda: names_in_folder(client, folder), until, timeout=SAVE_TIMEOUT_SECONDS, describe=describe)


def open_storage(page: Page) -> None:
    page.goto(STORAGE_PATH)
    expect(page.get_by_role("heading", name="Storage")).to_be_visible()
    expect(page.get_by_text("Loading storage...")).to_have_count(0)


def open_item_menu(page: Page, item_name: str) -> None:
    page.get_by_role("button", name=item_name, exact=True).click(button="right")


def test_file_is_uploaded_downloaded_renamed_and_deleted(
    editor_page: Page, user_client: ApiClient, tmp_path: Path
) -> None:
    page = editor_page
    folder = f"e2e-ui-folder-{unique_suffix()}"
    file_name = f"e2e-ui-file-{unique_suffix()}.txt"
    new_name = f"e2e-ui-renamed-{unique_suffix()}.txt"
    content = f"Uploaded through the storage page {unique_suffix()}.\n".encode()

    open_storage(page)
    page.get_by_role("button", name="Add files", exact=True).click()
    dialog = page.get_by_role("dialog").filter(has=page.get_by_role("heading", name="Add files"))
    dialog.get_by_label("Organize into folder").fill(folder)
    dialog.locator("input[type=file]").first.set_input_files(
        files=[{"name": file_name, "mimeType": "text/plain", "buffer": content}]
    )
    dialog.get_by_role("button", name="Add files").click()
    wait_for_names(user_client, folder, lambda names: file_name in names, f"{file_name} to be uploaded into {folder}")

    page.get_by_role("button", name=f"Expand {folder}").click()
    expect(page.get_by_role("button", name=file_name, exact=True)).to_be_visible()

    open_item_menu(page, file_name)
    with page.expect_download() as download_info:
        page.get_by_role("menuitem", name="Download", exact=True).click()
    download = download_info.value
    assert download.suggested_filename == file_name
    downloaded = tmp_path / file_name
    download.save_as(downloaded)
    assert downloaded.read_bytes() == content

    open_item_menu(page, file_name)
    page.get_by_role("menuitem", name="Rename").click()
    page.get_by_role("textbox", name="New name").fill(new_name)
    page.get_by_role("textbox", name="New name").press("Enter")
    wait_for_names(
        user_client, folder, lambda names: new_name in names and file_name not in names, f"{file_name} to be renamed"
    )
    expect(page.get_by_role("button", name=new_name, exact=True)).to_be_visible()

    open_item_menu(page, new_name)
    page.get_by_role("menuitem", name="Delete", exact=True).click()
    page.get_by_role("dialog").get_by_role("button", name="Delete", exact=True).click()
    expect(page.get_by_role("button", name=new_name, exact=True)).to_have_count(0)
    wait_for_names(user_client, folder, lambda names: new_name not in names, f"{new_name} to be deleted")


def test_deleted_file_is_restored_from_the_recycle_bin(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    folder = f"e2e-ui-bin-{unique_suffix()}"
    file_name = f"e2e-ui-restore-{unique_suffix()}.txt"
    user_client.post(
        "/api/storage/upload/stream",
        params={"path": folder, "filename": file_name},
        content=b"Restore me.\n",
        headers={"Content-Type": "application/octet-stream"},
    )
    user_client.delete("/api/storage/delete/", json={"paths": [f"{folder}/{file_name}"]}, expect=(200, 204))
    assert file_name not in names_in_folder(user_client, folder)

    restore_from_recycle_bin(page, STORAGE_BIN_PATH, file_name)
    wait_for_names(user_client, folder, lambda names: file_name in names, f"{file_name} to be restored")
