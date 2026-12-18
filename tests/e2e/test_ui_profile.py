"""Browser journeys for the profile page, as a fresh Viewer: personal API keys and the display name.

The key's secret is shown once, in the create dialog; the journey reads it there and calls the API
with it, so the journey proves the key a user copies from the UI really works, then stops working
once it is revoked or deleted. The key's stored state is read through the admin key list.
"""

import re

import pytest
from playwright.sync_api import Page, expect

from fixtures.ui import UiCredentials
from helpers.api import BASE_URL, ApiClient, page_results
from helpers.bootstrap import API_KEY_PREFIX, unique_suffix
from helpers.polling import poll
from helpers.redaction import register_secret

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30
REFUSED_STATUSES = (401, 403)


def keys_of_user(client: ApiClient, user_id: int) -> list[dict]:
    return page_results(client.get("/api/admin/api-keys/", params={"user": user_id}).json())


def status_of_key(client: ApiClient, user_id: int, key_name: str) -> str | None:
    """The stored status of the user's key with this name; None when it does not exist."""
    statuses = [key["status"] for key in keys_of_user(client, user_id) if key["name"] == key_name]
    return statuses[0] if statuses else None


def display_names_of(client: ApiClient, email: str) -> list[str]:
    users = page_results(client.get("/api/admin/users/", params={"search": email}).json())
    return [user["display_name"] for user in users if user["email"] == email]


def status_with_key(api_key: str, org_id: int) -> int:
    """Status of an org-scoped list read made with the key."""
    client = ApiClient.with_api_key(BASE_URL, api_key, org_id)
    try:
        return client.get("/api/graphs/", expect=None).status_code
    finally:
        client.close()


def test_personal_api_key_is_created_used_and_revoked(
    viewer_page: Page,
    viewer_account: tuple[UiCredentials, int],
    superadmin_client: ApiClient,
    org_id: int,
) -> None:
    page = viewer_page
    _, user_id = viewer_account
    key_name = f"e2e-ui-key-{unique_suffix()}"

    page.goto("/profile/api-keys")
    page.get_by_test_id("profile-api-key-create-button").locator("button").click()
    dialog = page.get_by_test_id("api-key-dialog")
    dialog.get_by_test_id("api-key-dialog-name-input").locator("input").fill(key_name)
    dialog.get_by_test_id("api-key-dialog-create-button").locator("button").click()
    # The key is shown once; the dialog's second step replaces the form.
    key_field = dialog.get_by_test_id("api-key-dialog-key").get_by_test_id("copy-field-value")
    expect(key_field).to_have_text(re.compile(rf"^{re.escape(API_KEY_PREFIX)}\S+$"))
    api_key = register_secret(key_field.inner_text())
    dialog.get_by_test_id("api-key-dialog-done-button").locator("button").click()

    assert (
        poll(
            lambda: status_of_key(superadmin_client, user_id, key_name),
            lambda status: status is not None,
            timeout=SAVE_TIMEOUT_SECONDS,
            describe=f"key {key_name} to be stored",
        )
        == "active"
    )
    expect(page.get_by_test_id("profile-api-key-name").filter(has_text=key_name)).to_be_visible()
    assert status_with_key(api_key, org_id) == 200

    page.get_by_test_id("profile-api-key-revoke-button").locator("button").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    poll(
        lambda: status_of_key(superadmin_client, user_id, key_name),
        lambda status: status == "revoked",
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"key {key_name} to be revoked",
    )
    assert status_with_key(api_key, org_id) in REFUSED_STATUSES

    page.get_by_test_id("profile-api-key-delete-button").locator("button").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    poll(
        lambda: status_of_key(superadmin_client, user_id, key_name),
        lambda status: status is None,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"key {key_name} to be deleted",
    )
    expect(page.get_by_test_id("profile-api-key-name")).to_have_count(0)
    assert status_with_key(api_key, org_id) in REFUSED_STATUSES


def test_display_name_is_changed_in_the_profile(
    viewer_page: Page, viewer_account: tuple[UiCredentials, int], superadmin_client: ApiClient
) -> None:
    page = viewer_page
    credentials, _ = viewer_account
    display_name = f"E2E Profile {unique_suffix()}"

    page.goto("/profile/overview")
    page.get_by_test_id("profile-edit-button").locator("button").click()
    page.get_by_test_id("profile-edit-full-name-input").locator("input").fill(display_name)
    page.get_by_test_id("profile-edit-save-button").locator("button").click()

    poll(
        lambda: display_names_of(superadmin_client, credentials.email),
        lambda names: names == [display_name],
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"display name of {credentials.email} to be stored",
    )
    expect(page.get_by_test_id("profile-display-name")).to_have_text(display_name)
