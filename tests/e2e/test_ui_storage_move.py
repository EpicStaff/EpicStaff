"""Browser journey for storage: move a file and a folder into another folder by drag and drop.

The tree rows are draggable (native HTML5 drag and drop); dropping a row on a folder row moves
it into that folder, a file row's drop target being its parent folder. There is no "Move"
entry in the context menu, drag and drop is the only way to move in the UI. Every step is
checked on the server through the API.
"""

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.polling import poll
from helpers.storage_files import download, listing, make_folder, upload

pytestmark = pytest.mark.ui

STORAGE_PATH = "/storage/files"
MOVE_TIMEOUT_SECONDS = 30
CONTENT = b"Moved by drag and drop.\n"


def open_storage(page: Page) -> None:
    page.goto(STORAGE_PATH)
    expect(page.get_by_test_id("files-page-title")).to_be_visible()
    expect(page.get_by_test_id("storage-loading")).to_have_count(0)


def tree_item(page: Page, item_name: str) -> Locator:
    """A file's or folder's row in the tree, found by its name."""
    return page.get_by_test_id("storage-tree-item").filter(has_text=item_name)


def expand(page: Page, folder_name: str) -> None:
    tree_item(page, folder_name).get_by_test_id("storage-tree-chevron-button").click()


def wait_for_entry(client: ApiClient, folder: str, name: str, *, present: bool) -> None:
    poll(
        lambda: name in listing(client, folder),
        lambda found: found is present,
        timeout=MOVE_TIMEOUT_SECONDS,
        describe=f"{name} to be {'in' if present else 'gone from'} {folder or 'the root'}",
    )


def test_file_is_moved_into_a_folder_by_drag_and_drop(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    suffix = unique_suffix()
    source, destination = f"e2e-ui-move-src-{suffix}", f"e2e-ui-move-dst-{suffix}"
    file_name = f"e2e-ui-moved-{suffix}.txt"
    make_folder(user_client, destination)
    upload(user_client, source, file_name, CONTENT)

    open_storage(page)
    expand(page, source)
    expect(tree_item(page, file_name)).to_be_visible()
    tree_item(page, file_name).drag_to(tree_item(page, destination))

    wait_for_entry(user_client, destination, file_name, present=True)
    wait_for_entry(user_client, source, file_name, present=False)
    assert download(user_client, f"{destination}/{file_name}") == CONTENT


def test_folder_is_moved_into_another_folder_with_its_files(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    suffix = unique_suffix()
    moved, destination = f"e2e-ui-move-folder-{suffix}", f"e2e-ui-move-into-{suffix}"
    file_name = f"inside-{suffix}.txt"
    make_folder(user_client, destination)
    upload(user_client, moved, file_name, CONTENT)

    open_storage(page)
    tree_item(page, moved).drag_to(tree_item(page, destination))

    wait_for_entry(user_client, destination, moved, present=True)
    wait_for_entry(user_client, "", moved, present=False)
    assert download(user_client, f"{destination}/{moved}/{file_name}") == CONTENT
