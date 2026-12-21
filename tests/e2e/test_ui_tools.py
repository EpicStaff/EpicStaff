"""Browser journeys for custom Python tools: create one through the dialog and delete it; type and edit its code.

The first journey keeps the code editor's working template and fills only the name and
description. The second types the code into the editor (Monaco). Every step is confirmed on
the server through the API, as the superadmin: the API tests' user has no tools permissions.
"""

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.polling import poll

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30


def tools_named(client: ApiClient, tool_name: str) -> list[dict]:
    tools = page_results(client.get("/api/python-code-tool/", params={"name": tool_name}).json())
    return [tool for tool in tools if tool["name"] == tool_name]


def tool_card(page: Page, tool_name: str) -> Locator:
    """The tool's card, found by the tool's name."""
    return page.get_by_test_id("tool-card").filter(has_text=tool_name)


def test_custom_tool_is_created_and_deleted(editor_page: Page, superadmin_client: ApiClient) -> None:
    page = editor_page
    tool_name = f"e2e_ui_tool_{unique_suffix()}"

    page.goto("/tools/custom")
    # Wait for the list: a tool created while it still loads is dropped from it until a reload
    # (the load replaces the list it had when it started), a race users can hit too.
    expect(page.get_by_test_id("tool-card").first).to_be_visible()
    page.get_by_test_id("tools-create-button").locator("button").click()
    dialog = page.get_by_test_id("custom-tool-dialog")
    dialog.get_by_test_id("custom-tool-name-input").locator("input").fill(tool_name)
    dialog.get_by_test_id("custom-tool-description-input").locator("textarea").fill(
        "Adds two numbers for the e2e suite."
    )
    dialog.get_by_test_id("custom-tool-dialog-save-button").click()

    [tool] = poll(
        lambda: tools_named(superadmin_client, tool_name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"tool {tool_name} to be created",
    )
    # The list starts with dozens of built-in tools; a user finds a new one by searching.
    page.get_by_test_id("tools-search-input").locator("input").fill(tool_name)
    expect(tool_card(page, tool_name)).to_be_visible()

    tool_card(page, tool_name).get_by_test_id("tool-card-menu-button").click()
    page.get_by_test_id("tool-card-menu-delete").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(tool_card(page, tool_name)).to_have_count(0)
    superadmin_client.get(f"/api/python-code-tool/{tool['id']}/", expect=404)


# The app loads Monaco as the `monaco` global; the editor inside the host is found by its DOM node.
EDITOR_IS_READY = """(host) => Boolean(window.monaco)
    && window.monaco.editor.getEditors().some((candidate) => host.contains(candidate.getDomNode()))"""
SET_EDITOR_CODE = """(host, code) => {
    const editor = window.monaco.editor.getEditors().find((candidate) => host.contains(candidate.getDomNode()));
    editor.setValue(code);
}"""


def type_code(page: Page, dialog: Locator, code: str) -> None:
    """Replace the code in the dialog's Monaco editor with `code`.

    Typing into Monaco's hidden textarea does not reach the editor reliably, and its typing rules
    (auto-indent, auto-closing brackets) would change the text; the editor's own `setValue` does
    neither, and the change reaches the form like an edit.
    """
    editor = dialog.get_by_test_id("custom-tool-code-editor")
    expect(editor).to_be_visible()
    page.wait_for_function(EDITOR_IS_READY, arg=editor.element_handle())
    editor.evaluate(SET_EDITOR_CODE, code)


def stored_code(client: ApiClient, tool_id: int) -> str:
    return client.get(f"/api/python-code-tool/{tool_id}/").json()["python_code"]["code"].strip()


def test_custom_tool_code_is_typed_and_edited(editor_page: Page, superadmin_client: ApiClient) -> None:
    page = editor_page
    tool_name = f"e2e_ui_code_tool_{unique_suffix()}"
    first_code = "def main(a, b): return a * b"
    edited_code = "def main(a, b): return a + b"

    page.goto("/tools/custom")
    expect(page.get_by_test_id("tool-card").first).to_be_visible()
    page.get_by_test_id("tools-create-button").locator("button").click()
    dialog = page.get_by_test_id("custom-tool-dialog")
    dialog.get_by_test_id("custom-tool-name-input").locator("input").fill(tool_name)
    dialog.get_by_test_id("custom-tool-description-input").locator("textarea").fill("Multiplies two numbers.")
    type_code(page, dialog, first_code)
    dialog.get_by_test_id("custom-tool-dialog-save-button").click()
    [tool] = poll(
        lambda: tools_named(superadmin_client, tool_name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"tool {tool_name} to be created",
    )
    assert stored_code(superadmin_client, tool["id"]) == first_code
    assert superadmin_client.get(f"/api/python-code-tool/{tool['id']}/").json()["use_storage"] is False

    # Reopen it from its card, change the code and the storage setting.
    page.get_by_test_id("tools-search-input").locator("input").fill(tool_name)
    tool_card(page, tool_name).click()
    expect(dialog).to_be_visible()
    type_code(page, dialog, edited_code)
    dialog.get_by_test_id("custom-tool-storage-toggle").click()
    dialog.get_by_test_id("custom-tool-dialog-save-button").click()
    poll(
        lambda: superadmin_client.get(f"/api/python-code-tool/{tool['id']}/").json(),
        lambda stored: stored["python_code"]["code"].strip() == edited_code and stored["use_storage"] is True,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"tool {tool_name} to store the edited code and storage setting",
    )

    # Delete: the dialog has closed after saving, so wait for the card, then use its menu.
    expect(dialog).to_have_count(0)
    tool_card(page, tool_name).get_by_test_id("tool-card-menu-button").click()
    page.get_by_test_id("tool-card-menu-delete").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(tool_card(page, tool_name)).to_have_count(0)
    superadmin_client.get(f"/api/python-code-tool/{tool['id']}/", expect=404)
