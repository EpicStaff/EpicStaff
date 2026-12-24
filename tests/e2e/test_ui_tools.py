"""Browser journeys for custom Python tools: create one in the agents page and delete it; type and edit its code.

Tools live in the explorer's Tools section, and a tool opens in the page's detail pane. The pane
has no Save button: a new tool is created once it has a name and a description, and every later
edit saves by itself. The first journey keeps the pane's code template and fills only the name
and description. The second types the code into the editor (Monaco). Every step is confirmed on
the server through the API, as the superadmin: the API tests' user has no tools permissions.
"""

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.polling import poll
from helpers.ui import open_tools_section, search_explorer, tool_row

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30


def tools_named(client: ApiClient, tool_name: str) -> list[dict]:
    tools = page_results(client.get("/api/python-code-tool/", params={"name": tool_name}).json())
    return [tool for tool in tools if tool["name"] == tool_name]


def start_new_python_tool(page: Page, tool_name: str, description: str) -> None:
    """Open an empty Python tool from the Tools section's "+" menu and fill its name and description."""
    open_tools_section(page).get_by_role("button", name="Add", exact=True).click()
    page.get_by_test_id("agents-explorer-menu-item-new-python-tool").click()
    page.locator("#custom-tool-name").fill(tool_name)
    page.locator("#custom-tool-description").fill(description)
    # Leaving the field saves.
    page.locator("#custom-tool-description").press("Tab")


def wait_for_tool(client: ApiClient, tool_name: str) -> dict:
    [tool] = poll(
        lambda: tools_named(client, tool_name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"tool {tool_name} to be created",
    )
    return tool


def find_tool_row(page: Page, tool_name: str) -> Locator:
    """Search for the tool: the list has dozens of built-in tools and loads page by page."""
    search_explorer(page, tool_name)
    row = tool_row(page, tool_name)
    expect(row).to_be_visible()
    return row


def delete_tool(page: Page, row: Locator) -> None:
    """Delete the tool from its row's menu and wait until the row is gone."""
    row.get_by_role("button", name="More actions").click()
    page.get_by_test_id("agents-explorer-menu-item-delete").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(row).to_have_count(0)


def test_custom_tool_is_created_and_deleted(editor_page: Page, superadmin_client: ApiClient) -> None:
    page = editor_page
    tool_name = f"e2e_ui_tool_{unique_suffix()}"
    description = "Adds two numbers for the e2e suite."

    start_new_python_tool(page, tool_name, description)
    tool = wait_for_tool(superadmin_client, tool_name)
    assert tool["description"] == description

    delete_tool(page, find_tool_row(page, tool_name))
    superadmin_client.get(f"/api/python-code-tool/{tool['id']}/", expect=404)


# The app loads Monaco as the `monaco` global; the editor inside the host is found by its DOM node.
EDITOR_IS_READY = """(host) => Boolean(window.monaco)
    && window.monaco.editor.getEditors().some((candidate) => host.contains(candidate.getDomNode()))"""
SET_EDITOR_CODE = """(host, code) => {
    const editor = window.monaco.editor.getEditors().find((candidate) => host.contains(candidate.getDomNode()));
    editor.setValue(code);
}"""
EDITOR_HOLDS_CODE = """([host, code]) => {
    const editor = window.monaco?.editor.getEditors().find((candidate) => host.contains(candidate.getDomNode()));
    return editor?.getValue().trim() === code;
}"""


def code_editor(page: Page) -> Locator:
    return page.locator("app-code-editor")


def type_code(page: Page, code: str) -> None:
    """Replace the code in the open tool's Monaco editor with `code`.

    Typing into Monaco's hidden textarea does not reach the editor reliably, and its typing rules
    (auto-indent, auto-closing brackets) would change the text; the editor's own `setValue` does
    neither, and the change reaches the form like an edit.
    """
    editor = code_editor(page)
    expect(editor).to_be_visible()
    page.wait_for_function(EDITOR_IS_READY, arg=editor.element_handle())
    editor.evaluate(SET_EDITOR_CODE, code)


def wait_for_stored_code(client: ApiClient, tool_id: int, code: str) -> None:
    poll(
        lambda: client.get(f"/api/python-code-tool/{tool_id}/").json()["python_code"]["code"].strip(),
        lambda stored: stored == code,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"tool {tool_id} to store the typed code",
    )


def test_custom_tool_code_is_typed_and_edited(editor_page: Page, superadmin_client: ApiClient) -> None:
    page = editor_page
    tool_name = f"e2e_ui_code_tool_{unique_suffix()}"
    first_code = "def main(a, b): return a * b"
    edited_code = "def main(a, b): return a + b"

    start_new_python_tool(page, tool_name, "Multiplies two numbers.")
    tool = wait_for_tool(superadmin_client, tool_name)
    type_code(page, first_code)
    wait_for_stored_code(superadmin_client, tool["id"], first_code)

    # Reopen it from its row: the editor holds the stored code. Change it.
    open_tools_section(page)
    find_tool_row(page, tool_name).get_by_text(tool_name, exact=True).click()
    expect(page.locator("#custom-tool-name")).to_have_value(tool_name)
    page.wait_for_function(EDITOR_HOLDS_CODE, arg=[code_editor(page).element_handle(), first_code])
    type_code(page, edited_code)
    wait_for_stored_code(superadmin_client, tool["id"], edited_code)

    delete_tool(page, tool_row(page, tool_name))
    superadmin_client.get(f"/api/python-code-tool/{tool['id']}/", expect=404)
