"""Browser journey: log in through the login page and switch the organization.

The user is a Viewer in two organizations, and each organization has one flow. The flow list
proves the organization switch reached the data, not only the account menu.
"""

import re

import pytest
from playwright.sync_api import Locator, Page, expect

from fixtures.ui import UiUser
from helpers.ui import log_in

pytestmark = pytest.mark.ui


def organization_row(page: Page, organization_name: str) -> Locator:
    """The organization's row in the open account menu (it also shows the user's role)."""
    return (
        page.locator("app-user-menu")
        .get_by_test_id("account-menu-organization")
        .filter(has_text=re.compile(rf"\b{re.escape(organization_name)}\b"))
    )


def flow_in_list(page: Page, flow_name: str) -> Locator:
    """The flow's entry in the flow list (the sidebar's recent flows link to it as well)."""
    return page.locator("app-flow-card").filter(has=page.get_by_text(flow_name, exact=True))


def expect_active_organization(page: Page, organization_name: str) -> None:
    """The account menu marks the active organization with `aria-current`."""
    page.get_by_test_id("account-menu-button").click()
    expect(organization_row(page, organization_name)).to_have_attribute("aria-current", "true")
    page.keyboard.press("Escape")


def test_user_logs_in_and_switches_organization(
    page: Page, ui_user: UiUser, own_org_graph: dict, other_org_graph: dict
) -> None:
    log_in(page, ui_user.email, ui_user.password)
    expect_active_organization(page, ui_user.home_org_name)

    page.goto("/flows")
    expect(flow_in_list(page, own_org_graph["name"])).to_be_visible()
    expect(page.get_by_text(other_org_graph["name"])).to_have_count(0)

    page.get_by_test_id("account-menu-button").click()
    organization_row(page, ui_user.other_org_name).click()

    expect(flow_in_list(page, other_org_graph["name"])).to_be_visible()
    expect(page.get_by_text(own_org_graph["name"])).to_have_count(0)
    expect_active_organization(page, ui_user.other_org_name)
