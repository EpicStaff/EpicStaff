"""Browser journey for custom Python tools: create one through the dialog, then delete it.

The dialog's code editor opens with a working template, so the journey keeps it and fills only
the name and description. Every step is confirmed on the server through the API, as the
superadmin: the API tests' user has no tools permissions.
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
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").click()
    expect(tool_card(page, tool_name)).to_have_count(0)
    superadmin_client.get(f"/api/python-code-tool/{tool['id']}/", expect=404)
