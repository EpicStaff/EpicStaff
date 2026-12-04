"""Browser journeys for webhook triggers: the trigger node in the editor, and the settings page.

The trigger and its flow are made through the API (`fixtures/webhooks.py`). In the editor the
node shows the trigger as online with a copyable URL, and "Run with test payload" runs the
flow without going through the webhook service (the session is flagged as a test run).

On the settings page a user with the webhook permissions creates a direct trigger (path, secret),
finds its card with the URL, changes its path, takes it offline and deletes it; every step is
confirmed on the server through `/api/webhook-triggers/`. The page's own toasts are not waited for.
"""

import uuid

import pytest
from playwright.sync_api import Locator, Page, expect

from fixtures.ui import UI_EDITOR_PERMISSIONS, create_ui_user
from fixtures.webhooks import WEBHOOK_NODE_NAME
from helpers.api import ApiClient, page_results
from helpers.bootstrap import FULL_CRUD, unique_suffix
from helpers.flows import CreatedFlow
from helpers.polling import poll, session_diagnostics, wait_for_session_status
from helpers.redaction import register_secret
from helpers.ui import log_in

pytestmark = pytest.mark.ui

SESSION_START_TIMEOUT_SECONDS = 60
RUN_TIMEOUT_SECONDS = 180
SAVE_TIMEOUT_SECONDS = 30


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


@pytest.fixture(scope="module")
def webhook_manager_role_id(superadmin_client: ApiClient, org_id: int) -> int:
    """The UI editor's permissions with full CRUD on webhook triggers (the editor only reads them)."""
    permissions = [
        permission for permission in UI_EDITOR_PERMISSIONS if permission["resource_type"] != "webhooks"
    ] + [{"resource_type": "webhooks", "actions": FULL_CRUD}]
    return superadmin_client.post(
        "/api/admin/roles/",
        json={"org_id": org_id, "name": f"E2E Webhook Manager {unique_suffix()}", "permissions": permissions},
        expect=201,
    ).json()["id"]


def select_option(page: Page, name: str) -> Locator:
    """The open dropdown's option whose name is exactly `name`."""
    return page.get_by_test_id("select-option").filter(has=page.get_by_text(name, exact=True))


def triggers_with_path(client: ApiClient, path: str) -> list[dict]:
    triggers = page_results(client.get("/api/webhook-triggers/", params={"limit": 1000}).json())
    return [trigger for trigger in triggers if trigger["path"] == path]


def test_webhook_trigger_is_created_edited_taken_offline_and_deleted_from_settings(
    page: Page,
    superadmin_client: ApiClient,
    anonymous_client: ApiClient,
    org_id: int,
    webhook_manager_role_id: int,
) -> None:
    credentials, _ = create_ui_user(superadmin_client, anonymous_client, org_id, webhook_manager_role_id)
    log_in(page, credentials.email, credentials.password)
    secret_name = f"e2e_ui_webhook_key_{unique_suffix()}"
    secret = superadmin_client.post(
        "/api/secrets/",
        json={"name": secret_name, "value": register_secret(f"e2e-ui-webhook-key-{uuid.uuid4().hex}")},
        expect=201,
    ).json()
    path = f"e2e-ui-hook-{unique_suffix()}"
    new_path = f"e2e-ui-hook-renamed-{unique_suffix()}"
    dialog = page.get_by_test_id("webhook-trigger-dialog")

    page.goto("/settings/webhook-triggers")
    page.get_by_test_id("webhooks-create-button").locator("button").click()
    dialog.get_by_test_id("webhook-trigger-field-path-input").locator("input").fill(path)
    dialog.get_by_test_id("webhook-trigger-field-provider-select").get_by_test_id("select-trigger").click()
    select_option(page, "Direct").click()
    dialog.get_by_test_id("webhook-trigger-field-auth-kind-select").get_by_test_id("select-trigger").click()
    select_option(page, "Webhook Node").click()
    dialog.get_by_test_id("webhook-trigger-field-auth-secret-select").get_by_test_id("select-trigger").click()
    select_option(page, secret_name).click()
    dialog.get_by_test_id("webhook-trigger-dialog-submit-button").locator("button").click()

    [trigger] = poll(
        lambda: triggers_with_path(superadmin_client, path),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"webhook trigger {path} to be created",
    )
    assert trigger["provider_type"] == "direct"
    assert trigger["is_enabled"] is True
    assert trigger["auth"]["kind"] == "webhook"
    assert trigger["auth"]["secret_id"] == secret["id"]
    assert trigger["live_url"].endswith(f"/webhooks/{trigger['public_id']}/{path}")
    card = page.get_by_test_id("webhook-trigger-card").filter(has_text=path)
    expect(card.get_by_test_id("webhook-trigger-live-url")).to_have_text(trigger["live_url"])

    # The path changes in the same dialog; the URL keeps the trigger's public id.
    card.hover()
    card.get_by_test_id("webhook-trigger-card-edit-button").click()
    dialog.get_by_test_id("webhook-trigger-field-path-input").locator("input").fill(new_path)
    dialog.get_by_test_id("webhook-trigger-dialog-submit-button").locator("button").click()
    renamed = poll(
        lambda: superadmin_client.get(f"/api/webhook-triggers/{trigger['id']}/").json(),
        lambda stored: stored["path"] == new_path,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"webhook trigger {trigger['id']} to get the path {new_path}",
    )
    assert renamed["live_url"].endswith(f"/webhooks/{trigger['public_id']}/{new_path}")
    renamed_card = page.get_by_test_id("webhook-trigger-card").filter(has_text=new_path)
    expect(renamed_card.get_by_test_id("webhook-trigger-live-url")).to_have_text(renamed["live_url"])

    # Going offline asks first.
    renamed_card.get_by_test_id("webhook-trigger-card-online-switch").locator("input").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").click()
    poll(
        lambda: superadmin_client.get(f"/api/webhook-triggers/{trigger['id']}/").json()["is_enabled"],
        lambda is_enabled: is_enabled is False,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"webhook trigger {trigger['id']} to go offline",
    )

    renamed_card.hover()
    renamed_card.get_by_test_id("webhook-trigger-card-delete-button").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").click()
    expect(renamed_card).to_have_count(0)
    poll(
        lambda: triggers_with_path(superadmin_client, new_path),
        lambda found: found == [],
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"webhook trigger {trigger['id']} to leave the list",
    )
