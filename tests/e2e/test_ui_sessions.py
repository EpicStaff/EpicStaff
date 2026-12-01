"""Browser journeys for session history: find a finished run in `/sessions`, open it, delete one.

Each journey runs its flow through the API first; the browser is spent on the history pages.
A session's row is found by its checkbox ("Select session <id>"): the id cell has no name of
its own. The list polls every 5 s, so a new session shows up within a poll.
"""

import re

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient
from helpers.flows import CreatedFlow, assert_session_ended, run_flow_and_wait

pytestmark = pytest.mark.ui

RUN_TIMEOUT_SECONDS = 180
# Two list polls (5 s each) and the page load.
LIST_REFRESH_TIMEOUT_MILLISECONDS = 15_000
FLOW_INPUTS = {"a": 2, "b": 3}


def session_row(page: Page, session_id: int) -> Locator:
    return page.get_by_role("row").filter(has=page.get_by_role("checkbox", name=f"Select session {session_id}"))


def finished_session(client: ApiClient, flow: CreatedFlow) -> int:
    run = run_flow_and_wait(client, flow.graph_id, FLOW_INPUTS, RUN_TIMEOUT_SECONDS)
    assert_session_ended(client, run.session_id, run.status)
    return run.session_id


def test_finished_session_is_listed_and_opened(
    editor_page: Page, user_client: ApiClient, runnable_python_flow: CreatedFlow
) -> None:
    page = editor_page
    session_id = finished_session(user_client, runnable_python_flow)

    page.goto("/sessions")
    row = session_row(page, session_id)
    expect(row).to_be_visible(timeout=LIST_REFRESH_TIMEOUT_MILLISECONDS)
    expect(row.get_by_text("Completed", exact=True)).to_be_visible()

    row.get_by_role("button", name="View session").click()
    expect(page).to_have_url(re.compile(rf"/graph/{runnable_python_flow.graph_id}/session/{session_id}$"))
    expect(page.get_by_role("button", name="Python Code Execution")).to_be_visible()
    expect(page.get_by_text("Completed", exact=True).first).to_be_visible()


def test_session_is_deleted_from_the_list(
    editor_page: Page, user_client: ApiClient, runnable_python_flow: CreatedFlow
) -> None:
    page = editor_page
    session_id = finished_session(user_client, runnable_python_flow)

    page.goto("/sessions")
    row = session_row(page, session_id)
    expect(row).to_be_visible(timeout=LIST_REFRESH_TIMEOUT_MILLISECONDS)
    row.get_by_role("button", name="Delete session").click()
    page.get_by_role("dialog").get_by_role("button", name="Delete", exact=True).click()

    expect(row).to_have_count(0, timeout=LIST_REFRESH_TIMEOUT_MILLISECONDS)
    user_client.get(f"/api/sessions/{session_id}/", expect=404)
