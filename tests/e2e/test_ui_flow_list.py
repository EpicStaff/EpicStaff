"""Browser journeys for the flow list beyond create, rename and delete: the tabs, flow labels and filter presets.

Flows are made through the API; the browser is spent on what the journey checks. A flow's labels are
attached from its Edit dialog and drive the list's filters. A saved filter preset is private to its
author, so the journey reads it through an API client of the same user. The flow list has no
templates yet: its Templates tab says so.
"""

import re

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.polling import poll

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30
FLOW_LABELS_PATH = "/api/labels/"
FLOW_PRESETS_PATH = "/api/flow-filter-presets/"


def create_graph(client: ApiClient, name: str, label_ids: list[int] | None = None) -> dict:
    return client.post(
        "/api/graphs/",
        json={"name": name, "time_to_live": 600, "label_ids": label_ids or []},
        expect=201,
    ).json()


def labels_named(client: ApiClient, label_name: str) -> list[dict]:
    labels = page_results(client.get(FLOW_LABELS_PATH, params={"limit": 1000}).json())
    return [label for label in labels if label["name"] == label_name]


def flow_card(page: Page, flow_name: str) -> Locator:
    """The flow's card in the flow list, found by its exact name."""
    return page.get_by_test_id("flow-card").filter(has=page.get_by_text(flow_name, exact=True))


def open_flow_list(page: Page, *flow_names: str) -> None:
    """Open the list and wait until these flows are shown: the page finishes loading before the next step."""
    page.goto("/flows")
    for flow_name in flow_names:
        expect(flow_card(page, flow_name)).to_be_visible()


def test_flow_list_tabs_switch_between_my_flows_and_templates(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    flow_name = f"e2e-ui-tabs-{unique_suffix()}"
    create_graph(user_client, flow_name)

    open_flow_list(page, flow_name)
    page.get_by_test_id("flows-tab-templates").click()
    expect(page).to_have_url(re.compile(r"/flows/templates$"))
    expect(page.get_by_test_id("flows-templates-empty")).to_be_visible()
    expect(page.get_by_test_id("flow-card")).to_have_count(0)

    page.get_by_test_id("flows-tab-my").click()
    expect(page).to_have_url(re.compile(r"/flows/my$"))
    expect(flow_card(page, flow_name)).to_be_visible()
    expect(page.get_by_test_id("flows-templates-empty")).to_have_count(0)


def test_flow_label_is_created_attached_and_filters_the_list(
    editor_page: Page, editor_client: ApiClient, user_client: ApiClient
) -> None:
    page = editor_page
    suffix = unique_suffix()
    label_name = f"e2e-flow-label-{suffix}"
    labelled_name = f"e2e-ui-labelled-{suffix}"
    plain_name = f"e2e-ui-plain-{suffix}"
    labelled_graph = create_graph(user_client, labelled_name)
    create_graph(user_client, plain_name)

    open_flow_list(page, labelled_name, plain_name)
    page.get_by_test_id("label-sidebar-add-button").click()
    name_input = page.get_by_test_id("label-sidebar-name-input")
    name_input.fill(label_name)
    name_input.press("Enter")
    [label] = poll(
        lambda: labels_named(editor_client, label_name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"flow label {label_name} to be created",
    )
    sidebar_item = page.get_by_test_id("label-sidebar-item").filter(has_text=label_name)
    expect(sidebar_item).to_be_visible()

    # Attach it to one flow from the card's Edit dialog.
    page.get_by_test_id("flows-search-input").locator("input").fill(labelled_name)
    expect(flow_card(page, labelled_name)).to_be_visible()
    expect(flow_card(page, plain_name)).to_have_count(0)
    flow_card(page, labelled_name).get_by_test_id("flow-card-menu-button").click()
    page.get_by_test_id("flow-card-menu-edit").locator("button").click()
    dialog = page.get_by_test_id("flow-rename-dialog")
    dialog.get_by_test_id("label-dropdown-trigger").click()
    page.get_by_test_id("label-dropdown-row").filter(has_text=label_name).click()
    page.get_by_test_id("label-dropdown-save-button").locator("button").click()
    dialog.get_by_test_id("flow-rename-save-button").locator("button").click()
    poll(
        lambda: user_client.get(f"/api/graphs/{labelled_graph['id']}/").json()["label_ids"],
        lambda label_ids: label_ids == [label["id"]],
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"flow {labelled_name} to carry label {label_name}",
    )
    expect(flow_card(page, labelled_name).get_by_test_id("flow-card-label").filter(has_text=label_name)).to_be_visible()

    # Filter by the label: only the labelled flow is left.
    page.get_by_test_id("flows-search-input").locator("input").fill("")
    expect(flow_card(page, plain_name)).to_be_visible()
    sidebar_item.click()
    expect(flow_card(page, labelled_name)).to_be_visible()
    expect(flow_card(page, plain_name)).to_have_count(0)
    expect(page.get_by_test_id("flow-card")).to_have_count(1)


def test_flow_filter_preset_is_saved_applied_and_deleted(
    editor_page: Page, editor_client: ApiClient, user_client: ApiClient
) -> None:
    page = editor_page
    suffix = unique_suffix()
    label_name = f"e2e-preset-label-{suffix}"
    preset_name = f"e2e-flow-preset-{suffix}"
    labelled_name = f"e2e-ui-preset-labelled-{suffix}"
    plain_name = f"e2e-ui-preset-plain-{suffix}"
    label = editor_client.post(FLOW_LABELS_PATH, json={"name": label_name}, expect=201).json()
    create_graph(user_client, labelled_name, [label["id"]])
    create_graph(user_client, plain_name)

    open_flow_list(page, labelled_name, plain_name)
    page.get_by_test_id("flows-filter-toggle-button").click()
    page.get_by_test_id("flows-filter-group-labels").click()
    page.get_by_test_id("flows-filter-option").filter(has_text=label_name).click()
    page.get_by_test_id("flows-filter-create-preset-button").click()
    page.get_by_test_id("flows-preset-name-input").fill(preset_name)
    page.get_by_test_id("flows-preset-save-button").click()

    def presets_named() -> list[dict]:
        presets = page_results(editor_client.get(FLOW_PRESETS_PATH, params={"limit": 1000}).json())
        return [preset for preset in presets if preset["name"] == preset_name]

    [preset] = poll(
        presets_named,
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"flow filter preset {preset_name} to be saved",
    )
    # Creating the preset applies its filter: only the labelled flow is left.
    expect(flow_card(page, labelled_name)).to_be_visible()
    expect(flow_card(page, plain_name)).to_have_count(0)

    # Clear the filter, then bring it back by applying the preset.
    page.get_by_test_id("flows-filter-clear-button").click()
    expect(flow_card(page, plain_name)).to_be_visible()
    preset_card = page.get_by_test_id("flows-preset-card").filter(has_text=preset_name)
    expect(preset_card).to_be_visible()
    preset_card.get_by_test_id("flows-preset-apply-button").click()
    expect(flow_card(page, labelled_name)).to_be_visible()
    expect(flow_card(page, plain_name)).to_have_count(0)

    # Delete it from the Presets tab (applying closed the sidebar).
    page.get_by_test_id("flows-filter-toggle-button").click()
    page.get_by_test_id("flows-filter-presets-tab").click()
    expect(preset_card).to_be_visible()
    preset_card.get_by_test_id("flows-preset-delete-button").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(preset_card).to_have_count(0)
    editor_client.get(f"{FLOW_PRESETS_PATH}{preset['id']}/", expect=404)
