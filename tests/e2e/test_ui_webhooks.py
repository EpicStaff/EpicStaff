"""Browser journeys for webhook triggers: the trigger node in the editor, and the settings list.

The trigger and its flow are made through the API (`fixtures/webhooks.py`). In the editor the
node shows the trigger as online with a copyable URL, and "Run with test payload" runs the
flow without going through the webhook service (the session is flagged as a test run).
"""

import pytest
from playwright.sync_api import Page, expect

from fixtures.webhooks import WEBHOOK_NODE_NAME
from helpers.api import ApiClient, page_results
from helpers.flows import CreatedFlow
from helpers.polling import poll, session_diagnostics, wait_for_session_status

pytestmark = pytest.mark.ui

SESSION_START_TIMEOUT_SECONDS = 60
RUN_TIMEOUT_SECONDS = 180


def test_webhook_node_shows_its_url_and_runs_a_test_payload(
    editor_page: Page, superadmin_client: ApiClient, webhook_flow: CreatedFlow, registered_webhook_trigger: dict
) -> None:
    page = editor_page

    page.goto(f"/flows/{webhook_flow.graph_id}")
    flow_name = page.get_by_test_id("flow-header-name")
    expect(flow_name.get_by_text(webhook_flow.created["name"], exact=True)).to_be_visible()
    page.get_by_test_id("flow-editor-node").filter(has_text=WEBHOOK_NODE_NAME).click()
    panel = page.get_by_test_id("node-panel")
    expect(panel.get_by_test_id("webhook-trigger-copy-url-button").locator("button")).to_be_visible()
    expect(panel.get_by_test_id("webhook-trigger-status")).to_have_attribute("aria-label", "Online")

    panel.get_by_test_id("node-panel-run-test-payload-button").click()
    [session] = poll(
        lambda: page_results(
            superadmin_client.get(
                "/api/sessions/", params={"graph_id": webhook_flow.graph_id, "is_test_run": "true"}
            ).json()
        ),
        lambda sessions: len(sessions) == 1,
        timeout=SESSION_START_TIMEOUT_SECONDS,
        describe=f"a test run of flow {webhook_flow.graph_id}",
    )
    status = wait_for_session_status(superadmin_client, session["id"], RUN_TIMEOUT_SECONDS)
    assert status == "end", session_diagnostics(superadmin_client, session["id"])


def test_webhook_trigger_is_listed_in_settings(editor_page: Page, registered_webhook_trigger: dict) -> None:
    page = editor_page

    page.goto("/settings/webhook-triggers")
    expect(page.get_by_test_id("webhook-triggers-title")).to_be_visible()
    # A card shows the trigger's name and its live URL, which carries the path.
    expect(
        page.get_by_test_id("webhook-trigger-live-url").filter(has_text=registered_webhook_trigger["live_url"])
    ).to_be_visible()
