"""Browser journey for the legacy `/staff` address.

The staff page no longer exists: the router sends `/staff` to the agents page, where the
organization's agents are listed in the explorer tree. The journey checks the redirect and
that a list entry's action (delete) reaches the server.
"""

import re

import pytest
from playwright.sync_api import Page, expect

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix

pytestmark = pytest.mark.ui


def test_staff_address_opens_the_agents_page(editor_page: Page, user_client: ApiClient, e2e_llm_config: dict) -> None:
    page = editor_page
    agent_name = f"e2e-ui-staff-agent-{unique_suffix()}"
    agent_id = user_client.post(
        "/api/agent-definitions/", json={"name": agent_name, "llm_config": e2e_llm_config["id"]}, expect=201
    ).json()["id"]

    page.goto("/staff")
    expect(page).to_have_url(re.compile(r"/agents$"))
    agent_row = page.locator("app-tree-node").filter(has=page.get_by_text(agent_name, exact=True))
    expect(agent_row).to_be_visible()

    agent_row.get_by_test_id("agents-tree-agent-menu-button").click()
    page.get_by_test_id("agents-explorer-menu-item-delete").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(agent_row).to_have_count(0)
    user_client.get(f"/api/agent-definitions/{agent_id}/", expect=404)
