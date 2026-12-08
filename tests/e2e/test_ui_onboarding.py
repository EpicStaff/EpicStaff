"""Browser journey for a user who belongs to no organization yet.

Such a user signs in and is held on the "registered, wait for your administrator" page: the app
resolves no workspace route for them, and the pages of the workspace send them back to it.
"""

import re

import pytest
from playwright.sync_api import Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import EMAIL_DOMAIN, new_password, unique_suffix
from helpers.ui import log_in

pytestmark = pytest.mark.ui


def test_user_without_organization_lands_on_the_unassigned_page(
    page: Page, superadmin_client: ApiClient
) -> None:
    email = f"e2e-ui-unassigned-{unique_suffix()}@{EMAIL_DOMAIN}"
    password = new_password()
    superadmin_client.post("/api/admin/users/", json={"email": email, "password": password}, expect=201)
    [user] = [
        user
        for user in page_results(superadmin_client.get("/api/admin/users/", params={"search": email}).json())
        if user["email"] == email
    ]
    assert user["memberships"] == []

    log_in(page, email, password)

    expect(page.get_by_test_id("unassigned-page")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/unassigned$"))
    # No workspace: no account menu with organizations, and a workspace page leads back here.
    expect(page.get_by_test_id("account-menu-button")).to_have_count(0)
    page.goto("/flows/my")
    expect(page.get_by_test_id("unassigned-page")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/unassigned$"))

    page.get_by_test_id("unassigned-logout-button").locator("button").click()
    expect(page).to_have_url(re.compile(r"/login"))
