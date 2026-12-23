"""Browser journey for the Virtual Environments page: list, open, delete.

The venv is declared through the API with no libraries, so building it needs nothing from the
package index. The journey waits for the build to end (completed or failed, both are fine here)
before deleting: deleting a venv that is still building is not what this journey is about.
The page's cards are compared with the API's list, and the delete is confirmed on the server.
"""

import pytest
from playwright.sync_api import Page, expect

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.polling import poll

pytestmark = pytest.mark.ui

VENV_BUILD_TIMEOUT_SECONDS = 180
LIST_LIMIT = 1000


def test_venv_is_listed_opened_and_deleted_from_the_page(superadmin_page: Page, superadmin_client: ApiClient) -> None:
    page = superadmin_page
    name = f"e2e venv ui {unique_suffix()}"
    venv = superadmin_client.post("/api/venvs/", json={"name": name, "libs": []}, expect=201).json()
    poll(
        lambda: superadmin_client.get(f"/api/venvs/{venv['id']}/").json(),
        lambda current: current["status"] in {"completed", "failed"},
        timeout=VENV_BUILD_TIMEOUT_SECONDS,
        interval=2.0,
        describe=f"venv {venv['id']} to finish building",
    )
    listed = superadmin_client.get("/api/venvs/", params={"limit": LIST_LIMIT}).json()["result"]
    assert name in {item["name"] for item in listed}

    page.goto("/venvs")
    cards = page.get_by_test_id("venv-card")
    card = cards.filter(has_text=name)
    expect(card).to_be_visible()
    # The page shows the organization's venvs, no more and no fewer than the API lists.
    expect(cards).to_have_count(len(listed))

    # Details: the card opens the edit dialog with the venv's name.
    card.get_by_test_id("venv-card-name-button").click()
    dialog = page.get_by_test_id("venv-dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_test_id("venv-dialog-name-input").locator("input")).to_have_value(name)
    dialog.get_by_test_id("venv-dialog-cancel-button").locator("button").click()
    expect(dialog).to_have_count(0)

    card.get_by_test_id("venv-card-menu").get_by_test_id("actions-menu-trigger").click()
    page.get_by_test_id("actions-menu-delete").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()

    expect(card).to_have_count(0)
    superadmin_client.get(f"/api/venvs/{venv['id']}/", expect=404)
