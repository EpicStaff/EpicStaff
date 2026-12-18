"""Browser journeys for tool labels and filter presets on the tools page.

Labels are created in the page's label sidebar, attached from a tool card's "Manage labels",
and used to filter the list. A saved filter preset is private to its author, so the journey
reads it through an API client of the same user. Tools are made through the API as the
superadmin (the API tests' user has no tools permissions). The agents page has no labels or
filter presets: its grouping is covered in `test_ui_agents.py`.
"""

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.polling import poll

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30
TOOL_CODE = "def main(a, b):\n    return a + b\n"


def create_tool(client: ApiClient, tool_name: str) -> dict:
    return client.post(
        "/api/python-code-tool/",
        json={
            "name": tool_name,
            "description": "Made for the labels journey.",
            "variables": [],
            "python_code": {"code": TOOL_CODE, "entrypoint": "main"},
        },
        expect=201,
    ).json()


def labels_named(client: ApiClient, label_name: str) -> list[dict]:
    labels = page_results(client.get("/api/tool-labels/", params={"name": label_name}).json())
    return [label for label in labels if label["name"] == label_name]


def tool_labels(client: ApiClient, tool_id: int) -> list[int]:
    return client.get(f"/api/python-code-tool/{tool_id}/").json()["labels"]


def tool_card(page: Page, tool_name: str) -> Locator:
    return page.get_by_test_id("tool-card").filter(has_text=tool_name)


def open_tools_page(page: Page) -> None:
    page.goto("/tools/custom")
    # Wait for the list (dozens of built-in tools): the page finishes loading before the next step.
    expect(page.get_by_test_id("tool-card").first).to_be_visible()


def test_tool_label_is_created_attached_filtered_and_removed(editor_page: Page, superadmin_client: ApiClient) -> None:
    page = editor_page
    suffix = unique_suffix()
    label_name = f"e2e-label-{suffix}"
    labelled_name = f"e2e_ui_labelled_{suffix}"
    plain_name = f"e2e_ui_plain_{suffix}"
    labelled_tool = create_tool(superadmin_client, labelled_name)
    create_tool(superadmin_client, plain_name)

    open_tools_page(page)
    page.get_by_test_id("label-sidebar-add-button").click()
    name_input = page.get_by_test_id("label-sidebar-name-input")
    name_input.fill(label_name)
    name_input.press("Enter")
    [label] = poll(
        lambda: labels_named(superadmin_client, label_name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"label {label_name} to be created",
    )
    sidebar_item = page.get_by_test_id("label-sidebar-item").filter(has_text=label_name)
    expect(sidebar_item).to_be_visible()

    # Attach it to one tool from the card's menu.
    page.get_by_test_id("tools-search-input").locator("input").fill(labelled_name)
    expect(tool_card(page, labelled_name)).to_be_visible()
    tool_card(page, labelled_name).get_by_test_id("tool-card-menu-button").click()
    page.get_by_test_id("tool-card-menu-manage-labels").click()
    page.get_by_test_id("label-dropdown-row").filter(has_text=label_name).click()
    page.get_by_test_id("label-dropdown-save-button").locator("button").click()
    poll(
        lambda: tool_labels(superadmin_client, labelled_tool["id"]),
        lambda labels: labels == [label["id"]],
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"tool {labelled_name} to carry label {label_name}",
    )

    # Filter by the label: only the labelled tool is left (the built-in tools have no labels).
    page.get_by_test_id("tools-search-input").locator("input").fill("")
    expect(tool_card(page, plain_name)).to_be_visible()
    sidebar_item.click()
    expect(tool_card(page, labelled_name)).to_be_visible()
    expect(page.get_by_test_id("tool-card")).to_have_count(1)

    # Remove the label: it leaves the sidebar and the server, and the tool no longer carries it.
    sidebar_item.hover()
    sidebar_item.get_by_test_id("label-sidebar-delete-button").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(sidebar_item).to_have_count(0)
    poll(
        lambda: labels_named(superadmin_client, label_name),
        lambda found: not found,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"label {label_name} to be deleted",
    )
    assert tool_labels(superadmin_client, labelled_tool["id"]) == []


def test_tool_filter_preset_is_saved_and_deleted(
    editor_page: Page, editor_client: ApiClient, superadmin_client: ApiClient
) -> None:
    page = editor_page
    suffix = unique_suffix()
    label_name = f"e2e-preset-label-{suffix}"
    preset_name = f"e2e-preset-{suffix}"
    labelled_name = f"e2e_ui_preset_labelled_{suffix}"
    plain_name = f"e2e_ui_preset_plain_{suffix}"
    label = superadmin_client.post("/api/tool-labels/", json={"name": label_name}, expect=201).json()
    labelled_tool = create_tool(superadmin_client, labelled_name)
    superadmin_client.patch(f"/api/python-code-tool/{labelled_tool['id']}/", json={"labels": [label["id"]]}, expect=200)
    create_tool(superadmin_client, plain_name)

    open_tools_page(page)
    expect(tool_card(page, plain_name)).to_be_visible()
    page.get_by_test_id("tools-filter-toggle-button").click()
    page.get_by_test_id("tools-filter-group-labels").click()
    page.get_by_test_id("tools-filter-option").filter(has_text=label_name).click()
    page.get_by_test_id("tools-filter-create-preset-button").click()
    page.get_by_test_id("tools-preset-name-input").fill(preset_name)
    page.get_by_test_id("tools-preset-save-button").click()

    def presets_named() -> list[dict]:
        presets = page_results(editor_client.get("/api/tool-filter-presets/").json())
        return [preset for preset in presets if preset["name"] == preset_name]

    [preset] = poll(
        presets_named,
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"filter preset {preset_name} to be saved",
    )
    # The preset's filter is applied to the list as it is created: only the labelled tool is left.
    expect(tool_card(page, labelled_name)).to_be_visible()
    expect(page.get_by_test_id("tool-card")).to_have_count(1)

    preset_card = page.get_by_test_id("tools-preset-card").filter(has_text=preset_name)
    expect(preset_card).to_be_visible()
    preset_card.get_by_test_id("tools-preset-delete-button").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(preset_card).to_have_count(0)
    editor_client.get(f"/api/tool-filter-presets/{preset['id']}/", expect=404)
