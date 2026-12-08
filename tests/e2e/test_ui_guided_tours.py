"""Browser journeys for the guided tours: auto-start once, saved on close, replay from the Help menu.

Quick Start is the one tour that starts by itself (until the user has completed it) and the app registers
no other: it needs LLM configs create and update, which the UI editor role has. The other UI fixtures finish
it on purpose, so the auto-start journey creates its own user who has not. Closing the tour (or finishing or
skipping it) saves it as completed in the user's profile; the journey reads the profile through the API with
the user's own login.
"""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect

from fixtures.ui import QUICK_START_TOUR_KEY, UiCredentials
from helpers.api import BASE_URL, ApiClient
from helpers.bootstrap import EMAIL_DOMAIN, new_password, unique_suffix
from helpers.polling import poll
from helpers.redaction import protect
from helpers.ui import log_in

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30


@pytest.fixture
def new_user_account(superadmin_client: ApiClient, org_id: int, ui_editor_role_id: int) -> UiCredentials:
    """A UI editor who has not completed any tour (not logged in on the page)."""
    credentials = UiCredentials(email=f"e2e-ui-tour-{unique_suffix()}@{EMAIL_DOMAIN}", password=new_password())
    superadmin_client.post(
        "/api/admin/users/",
        json={
            "email": credentials.email,
            "password": credentials.password,
            "organization_id": org_id,
            "role_id": ui_editor_role_id,
        },
        expect=201,
    )
    return credentials


@pytest.fixture
def new_user_client(new_user_account: UiCredentials, anonymous_client: ApiClient, org_id: int) -> Iterator[ApiClient]:
    """The new user's own API client, for reading the profile. One login of that email."""
    login = protect(
        anonymous_client.post(
            "/api/auth/login/",
            json={"email": new_user_account.email, "password": new_user_account.password},
            expect=200,
        ).json()
    )
    client = ApiClient.with_jwt(BASE_URL, login["access"], org_id)
    del login
    try:
        yield client
    finally:
        client.close()


def completed_tours(client: ApiClient) -> list[str]:
    return client.get("/api/profile/").json()["completed_tours"]


def close_tour(page: Page) -> None:
    popover = page.get_by_test_id("tour-popover")
    popover.get_by_test_id("tour-popover-close-button").locator("button").click()
    expect(popover).to_have_count(0)


def test_quick_start_starts_by_itself_is_saved_when_closed_and_does_not_return(
    page: Page, new_user_account: UiCredentials, new_user_client: ApiClient
) -> None:
    assert completed_tours(new_user_client) == []

    log_in(page, new_user_account.email, new_user_account.password)
    expect(page.get_by_test_id("tour-popover")).to_be_visible()
    assert completed_tours(new_user_client) == [], "the tour is saved when it ends, not when it starts"

    close_tour(page)
    poll(
        lambda: completed_tours(new_user_client),
        lambda tours: QUICK_START_TOUR_KEY in tours,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"tour {QUICK_START_TOUR_KEY} to be saved as completed",
    )

    page.reload()
    # The Help row is there once the app has loaded the profile, the point where auto-start would have run.
    expect(page.get_by_test_id("sidenav-help-button")).to_be_visible()
    page.wait_for_load_state("networkidle")
    expect(page.get_by_test_id("tour-popover")).to_have_count(0)


def test_tour_is_replayed_from_the_help_menu(editor_page: Page) -> None:
    page = editor_page
    # `editor_page` completed Quick Start before login, so nothing has started by itself.
    expect(page.get_by_test_id("sidenav-help-button")).to_be_visible()
    page.wait_for_load_state("networkidle")
    expect(page.get_by_test_id("tour-popover")).to_have_count(0)

    page.get_by_test_id("sidenav-help-button").click()
    page.get_by_test_id(f"help-menu-tour-{QUICK_START_TOUR_KEY}").click()
    expect(page.get_by_test_id("tour-popover")).to_be_visible()

    close_tour(page)
