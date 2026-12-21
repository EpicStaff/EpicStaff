"""Browser journeys for flow versions in the recycle bin.

A version deleted from Version history goes to the bin's Flow versions tab and is restored
into its flow's history. A version whose flow is in the bin comes back as a new flow made
from it, after a warning; versions of one binned flow restored together share one new flow.
A binned flow shows its nodes and its versions in their own columns and lists.

Flows and versions are made and binned through the API; the browser is spent on what the
journey checks. Wording is never asserted: counts and names are the data the page carries.
"""

import re

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flow_versions import (
    bin_flow,
    binned_flow_ids,
    binned_version_ids,
    history_version_ids,
    live_flows_named,
    save_version,
)
from helpers.flows import create_flow
from helpers.payloads import python_flow_save_payload, start_end_flow_save_payload
from helpers.ui import open_recycle_bin_row, recycle_bin_row

pytestmark = pytest.mark.ui

FLOWS_BIN_PATH = "/recycle-bin/flows"
FLOW_VERSIONS_BIN_PATH = "/recycle-bin/flow-versions"
# python_flow_save_payload holds Start, one Python node and End; the bin counts named nodes
# only (Start and End have no name), so the flow shows one node.
PYTHON_FLOW_NODE_COUNT = "1"


def new_flow_name(flow_name: str, version_name: str) -> str:
    """How "Create flow from version" names a flow made from a version."""
    return f"{flow_name} from {version_name}"


def show_version_history(page: Page) -> Locator:
    """Open Version history from the open editor's Save options; return the panel."""
    page.get_by_test_id("flow-header-save-options-button").click()
    page.get_by_test_id("save-dropdown-version-history").click()
    panel = page.get_by_test_id("version-history-panel")
    expect(panel).to_be_visible()
    return panel


def open_version_history(page: Page, graph_id: int, flow_name: str) -> Locator:
    page.goto(f"/flows/{graph_id}")
    expect(page.get_by_test_id("flow-header-name").get_by_text(flow_name, exact=True)).to_be_visible()
    return show_version_history(page)


def version_card(panel: Locator, version_name: str) -> Locator:
    return panel.get_by_test_id("version-history-card").filter(has_text=version_name)


def tick_row(page: Page, item_name: str) -> None:
    """Select a bin row by its checkbox, then move the pointer off it.

    The checkbox's hover tooltip names the row and stays open while the pointer rests on it,
    covering the neighbouring row's checkbox; moving away closes it before the next click.
    """
    checkbox = recycle_bin_row(page, item_name).get_by_test_id("recycle-bin-row-checkbox").locator("input")
    checkbox.click()
    expect(checkbox).to_be_checked()
    page.mouse.move(0, 0)


def expand_row(row: Locator, item_name: str) -> None:
    """Open a bin row's details and contents by clicking its name."""
    row.get_by_text(item_name, exact=True).click()


def test_deleted_version_is_binned_and_restored_into_its_flow(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    suffix = unique_suffix()
    flow_name = f"e2e-ui-versioned-flow-{suffix}"
    version_name = f"e2e-ui-version-{suffix}"
    flow = create_flow(user_client, flow_name, start_end_flow_save_payload)
    version = save_version(user_client, flow.graph_id, version_name)

    panel = open_version_history(page, flow.graph_id, flow_name)
    card = version_card(panel, version_name)
    card.get_by_test_id("version-history-card-menu-button").locator("button").click()
    page.get_by_test_id("version-history-delete-menu-item").click()
    page.get_by_test_id("bulk-delete-dialog").get_by_test_id("bulk-delete-dialog-confirm-button").locator(
        "button"
    ).click()
    expect(card).to_have_count(0)
    assert binned_version_ids(user_client, version_name) == {version["id"]}

    row = open_recycle_bin_row(page, FLOW_VERSIONS_BIN_PATH, version_name)
    expand_row(row, version_name)
    # The entry names the flow the version belongs to.
    expect(page.get_by_text(flow_name, exact=True)).to_be_visible()
    # Its flow is live: no warning, the version goes straight back.
    row.get_by_test_id("recycle-bin-restore-button").locator("button").click()
    expect(recycle_bin_row(page, version_name)).to_have_count(0)

    panel = open_version_history(page, flow.graph_id, flow_name)
    expect(version_card(panel, version_name)).to_be_visible()
    assert history_version_ids(user_client, flow.graph_id) == {version["id"]}


def test_version_of_binned_flow_comes_back_as_new_flow(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    suffix = unique_suffix()
    flow_name = f"e2e-ui-binned-versioned-flow-{suffix}"
    restored_name = f"e2e-ui-restored-version-{suffix}"
    kept_name = f"e2e-ui-kept-version-{suffix}"
    flow = create_flow(user_client, flow_name, python_flow_save_payload)
    restored = save_version(user_client, flow.graph_id, restored_name)
    save_version(user_client, flow.graph_id, kept_name)
    bin_flow(user_client, flow.graph_id)

    # The flow's nodes and versions are counted in their own columns, and listed under their own headings.
    flow_row = open_recycle_bin_row(page, FLOWS_BIN_PATH, flow_name)
    expect(flow_row.get_by_test_id("recycle-bin-row-count")).to_have_text(PYTHON_FLOW_NODE_COUNT)
    expect(flow_row.get_by_test_id("recycle-bin-row-group-count")).to_have_text("2")
    expand_row(flow_row, flow_name)
    expect(page.get_by_test_id("recycle-bin-contents-heading-count")).to_have_text([PYTHON_FLOW_NODE_COUNT, "2"])

    version_row = open_recycle_bin_row(page, FLOW_VERSIONS_BIN_PATH, restored_name)
    version_row.get_by_test_id("recycle-bin-restore-button").locator("button").click()
    # Its flow is in the bin: the restore asks first, as it makes a new flow.
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(recycle_bin_row(page, restored_name)).to_have_count(0)
    [created_flow] = live_flows_named(user_client, f"{flow_name} from ")
    assert created_flow["name"] == new_flow_name(flow_name, restored_name)

    # The toast's action is the only way to the new flow from here; hovering keeps the toast open.
    page.get_by_test_id("toast-action-button").click()
    expect(page).to_have_url(re.compile(rf"/flows/{created_flow['id']}$"))
    expect(page.get_by_test_id("flow-header-name").get_by_text(created_flow["name"], exact=True)).to_be_visible()
    panel = show_version_history(page)
    expect(version_card(panel, restored_name)).to_be_visible()
    expect(version_card(panel, kept_name)).to_have_count(0)

    assert history_version_ids(user_client, created_flow["id"]) == {restored["id"]}
    assert flow.graph_id in binned_flow_ids(user_client, flow_name)


def test_versions_of_one_binned_flow_restored_together_share_one_new_flow(
    editor_page: Page, user_client: ApiClient
) -> None:
    page = editor_page
    suffix = unique_suffix()
    flow_name = f"e2e-ui-bulk-versioned-flow-{suffix}"
    older_name = f"e2e-ui-older-version-{suffix}"
    newer_name = f"e2e-ui-newer-version-{suffix}"
    flow = create_flow(user_client, flow_name, start_end_flow_save_payload)
    older = save_version(user_client, flow.graph_id, older_name)
    newer = save_version(user_client, flow.graph_id, newer_name)
    bin_flow(user_client, flow.graph_id)

    open_recycle_bin_row(page, FLOW_VERSIONS_BIN_PATH, older_name)
    for version_name in (older_name, newer_name):
        tick_row(page, version_name)
    page.get_by_test_id("recycle-bin-restore-selected-button").locator("button").click()
    # One warning for the whole selection; a second one would leave a row behind.
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(recycle_bin_row(page, older_name)).to_have_count(0)
    expect(recycle_bin_row(page, newer_name)).to_have_count(0)
    expect(page.get_by_test_id("confirm-dialog")).to_have_count(0)

    # One new flow, made from the newest version, holds both.
    [created_flow] = live_flows_named(user_client, f"{flow_name} from ")
    assert created_flow["name"] == new_flow_name(flow_name, newer_name)
    assert history_version_ids(user_client, created_flow["id"]) == {older["id"], newer["id"]}
    assert flow.graph_id in binned_flow_ids(user_client, flow_name)


def test_binned_flow_without_versions_lists_only_its_nodes(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    flow_name = f"e2e-ui-unversioned-flow-{unique_suffix()}"
    flow = create_flow(user_client, flow_name, python_flow_save_payload)
    bin_flow(user_client, flow.graph_id)

    row = open_recycle_bin_row(page, FLOWS_BIN_PATH, flow_name)
    expect(row.get_by_test_id("recycle-bin-row-count")).to_have_text(PYTHON_FLOW_NODE_COUNT)
    expect(row.get_by_test_id("recycle-bin-row-group-count")).to_have_text("0")
    expand_row(row, flow_name)
    # One list, under the nodes' heading; no versions heading.
    expect(page.get_by_test_id("recycle-bin-contents-heading-count")).to_have_text([PYTHON_FLOW_NODE_COUNT])
