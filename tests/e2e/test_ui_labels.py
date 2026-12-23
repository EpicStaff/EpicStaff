"""Browser journey for tool labels in the Tools section of the agents page.

A label is created from an open tool's Labels field, which puts it on the tool; the section's
filter narrows the list by label, and its label list is where a label is deleted. Tools are made
through the API as the superadmin (the API tests' user has no tools permissions). Agent labels
work the same way and are covered in `test_ui_agents.py`.
"""

import pytest
from playwright.sync_api import Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.polling import poll
from helpers.ui import (
    close_label_picker,
    create_label_in_picker,
    delete_label_in_filter,
    open_label_picker,
    open_section_filter,
    open_tools_section,
    search_explorer,
    tool_row,
)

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


def test_tool_label_is_created_attached_filtered_and_removed(editor_page: Page, superadmin_client: ApiClient) -> None:
    page = editor_page
    suffix = unique_suffix()
    label_name = f"e2e-label-{suffix}"
    labelled_name = f"e2e_ui_labelled_{suffix}"
    plain_name = f"e2e_ui_plain_{suffix}"
    labelled_tool = create_tool(superadmin_client, labelled_name)
    create_tool(superadmin_client, plain_name)

    open_tools_section(page)
    # The list loads page by page; the search leaves this journey's two tools.
    search_explorer(page, suffix)
    expect(tool_row(page, plain_name)).to_be_visible()

    # Create the label from the open tool's Labels field: the tool gets it.
    tool_row(page, labelled_name).get_by_text(labelled_name, exact=True).click()
    picker = open_label_picker(page)
    create_label_in_picker(picker, label_name)
    [label] = poll(
        lambda: labels_named(superadmin_client, label_name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"label {label_name} to be created",
    )
    poll(
        lambda: tool_labels(superadmin_client, labelled_tool["id"]),
        lambda labels: labels == [label["id"]],
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"tool {labelled_name} to carry label {label_name}",
    )
    close_label_picker(page, picker)

    # Filter by the label: only the labelled tool is left.
    label_filter = open_section_filter(page, "tools")
    label_filter.get_by_role("checkbox", name=label_name).click()
    expect(tool_row(page, plain_name)).to_have_count(0)
    expect(tool_row(page, labelled_name)).to_be_visible()

    # Delete the label: the tool no longer carries it, and nothing is filtered any more.
    delete_label_in_filter(page, label_filter, label_name)
    expect(tool_row(page, plain_name)).to_be_visible()
    poll(
        lambda: labels_named(superadmin_client, label_name),
        lambda found: not found,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"label {label_name} to be deleted",
    )
    assert tool_labels(superadmin_client, labelled_tool["id"]) == []
