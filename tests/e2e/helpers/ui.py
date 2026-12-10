"""Browser steps shared by the UI journeys."""

import re

import pytest
from playwright.sync_api import Locator, Page, expect

# After the login request the app loads the profile, permissions and the first page; on a
# loaded machine that takes longer than expect's default 5 s.
LOGIN_REDIRECT_TIMEOUT_MILLISECONDS = 30_000


def log_in(page: Page, email: str, password: str) -> None:
    """Log in through the login page and wait until the app has left it."""
    page.goto("/login")
    page.get_by_test_id("login-email-input").locator("input").fill(email)
    page.get_by_test_id("login-password-input").locator("input").fill(password)
    page.get_by_test_id("login-submit-button").locator("button").click()
    try:
        expect(page).not_to_have_url(re.compile(r"/login"), timeout=LOGIN_REDIRECT_TIMEOUT_MILLISECONDS)
    except AssertionError:
        # Login is throttled: say so instead of a bare URL timeout.
        if page.get_by_test_id("login-error-message").filter(has_text="Too many login attempts").count():
            pytest.fail(
                f"login of {email} was throttled (5 a minute per IP + email, 20 a minute per IP)", pytrace=False
            )
        raise


def switch_organization(page: Page, organization_name: str) -> None:
    """Make the organization active from the account menu, then confirm the menu marks it.

    The active organization is remembered per user, so a user who also belongs to other
    organizations may log in to one of those. Admin lists filter by the active organization.
    """
    account_menu = page.get_by_test_id("account-menu-button")
    # Rows of the open account menu only: pages such as the workspace overview have org buttons
    # too. Whole words: the row also shows the user's role, and other names may contain this one.
    organization_row = (
        page.locator("app-user-menu")
        .get_by_test_id("account-menu-organization")
        .filter(has_text=re.compile(rf"\b{re.escape(organization_name)}\b"))
    )
    account_menu.click()
    organization_row.click()
    # Clicking the active organization does nothing and leaves the menu open.
    page.keyboard.press("Escape")
    expect(account_menu).to_have_attribute("aria-expanded", "false")
    account_menu.click()
    expect(organization_row).to_have_attribute("aria-current", "true")
    page.keyboard.press("Escape")


def recycle_bin_row(page: Page, item_name: str) -> Locator:
    """An item's row in an open recycle-bin tab, found by the item's name."""
    return page.get_by_test_id("recycle-bin-row").filter(has_text=item_name)


def open_recycle_bin_row(page: Page, tab_path: str, item_name: str) -> Locator:
    """Open a recycle-bin tab and wait until the item's row is there."""
    page.goto(tab_path)
    row = recycle_bin_row(page, item_name)
    expect(row).to_be_visible()
    return row


def restore_row(page: Page, row: Locator, item_name: str) -> None:
    """Restore the item (no confirmation) and wait until its row has left the bin."""
    row.get_by_test_id("recycle-bin-restore-button").locator("button").click()
    expect(recycle_bin_row(page, item_name)).to_have_count(0)


def restore_from_recycle_bin(page: Page, tab_path: str, item_name: str) -> None:
    restore_row(page, open_recycle_bin_row(page, tab_path, item_name), item_name)


# Pointer moves between press and release: the canvas needs intermediate moves to see a drag.
DRAG_STEPS = 15


def output_port(scope: Page | Locator, role: str) -> Locator:
    """A canvas port by its role suffix; the canvas library writes the id as "<node id>_<role>"."""
    return scope.locator(f'[data-f-output-id$="_{role}"]')


def input_port(scope: Page | Locator, role: str) -> Locator:
    return scope.locator(f'[data-f-input-id$="_{role}"]')


def center(locator: Locator) -> tuple[float, float]:
    box = locator.bounding_box()
    assert box is not None, f"{locator} has no box on screen"
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def drag_connection(page: Page, source: Locator, target: Locator) -> None:
    """Drag from one port to another with real pointer moves (`drag_to` is not enough for the canvas)."""
    source_x, source_y = center(source)
    target_x, target_y = center(target)
    page.mouse.move(source_x, source_y)
    page.mouse.down()
    page.mouse.move(target_x, target_y, steps=DRAG_STEPS)
    page.mouse.up()
