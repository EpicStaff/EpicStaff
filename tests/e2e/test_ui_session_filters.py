"""Browser journey for the filters of the global sessions page (`/sessions`): by flow, then by status.

The rows come from `session_dataset` (runs made through the API): one flow with two sessions that
ended and one that failed, another flow with one that ended. Rows are found by `session-row-<id>`.
Every filter change reloads the list from the server, and a reload shows a spinner in place of
the rows, so the checks wait for the rows to appear or leave.
"""

import pytest
from playwright.sync_api import Locator, Page, expect

from fixtures.sessions import SessionDataset

pytestmark = pytest.mark.ui

# The page load, then the list request after each filter change.
LIST_TIMEOUT_MILLISECONDS = 15_000


def session_row(page: Page, session_id: int) -> Locator:
    return page.get_by_test_id(f"session-row-{session_id}")


def filter_by_flow(page: Page, flow_name: str) -> None:
    """Pick one flow in the Flow Name filter and save."""
    page.get_by_test_id("session-flow-filter-toggle").click()
    page.get_by_test_id("session-flow-filter-search").fill(flow_name)
    page.get_by_test_id("session-flow-filter-option").filter(has=page.get_by_text(flow_name, exact=True)).click()
    page.get_by_test_id("session-flow-filter-save").click()


def filter_by_status(page: Page, status: str) -> None:
    """Add a status (`error`, `end`, ...) to the Status filter; the menu stays open for more."""
    page.get_by_test_id("session-status-filter-toggle").click()
    page.get_by_test_id(f"session-status-filter-option-{status}").click()
    page.keyboard.press("Escape")


def test_sessions_are_filtered_by_flow_and_status(editor_page: Page, session_dataset: SessionDataset) -> None:
    page = editor_page
    page.goto("/sessions")
    # Any row: the list has loaded. A given session may be past the first page once a full run has
    # made hundreds; the flow filter below brings this test's sessions in.
    expect(page.locator('[data-test^="session-row-"]').first).to_be_visible(timeout=LIST_TIMEOUT_MILLISECONDS)

    filter_by_flow(page, session_dataset.mixed_flow.created["name"])

    for session_id in session_dataset.mixed_ids:
        expect(session_row(page, session_id)).to_be_visible(timeout=LIST_TIMEOUT_MILLISECONDS)
    expect(session_row(page, session_dataset.plain_ended_id)).to_have_count(0)

    filter_by_status(page, "error")

    expect(session_row(page, session_dataset.failed_id)).to_be_visible(timeout=LIST_TIMEOUT_MILLISECONDS)
    expect(
        session_row(page, session_dataset.failed_id).get_by_test_id("session-status").get_by_text("Error", exact=True)
    ).to_be_visible()
    expect(session_row(page, session_dataset.first_ended_id)).to_have_count(0)
    expect(session_row(page, session_dataset.second_ended_id)).to_have_count(0)
