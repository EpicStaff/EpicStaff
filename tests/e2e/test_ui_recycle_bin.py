"""Browser journeys for the recycle bin: restore a flow, restore an agent, restore under a taken name.

Items are binned through the API (DELETE moves them to the bin) and restored in the browser.
Restoring needs no confirmation. Deleting permanently is for superadmins only, so the editor
never sees that button.
"""

import pytest
from playwright.sync_api import Page, expect

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import create_flow
from helpers.payloads import start_end_flow_save_payload
from helpers.ui import open_recycle_bin_row, restore_from_recycle_bin, restore_row

pytestmark = pytest.mark.ui

FLOWS_BIN_PATH = "/recycle-bin/flows"
AGENTS_BIN_PATH = "/recycle-bin/agents"


def binned_flow(client: ApiClient, name: str) -> int:
    graph_id = create_flow(client, name, start_end_flow_save_payload).graph_id
    client.delete(f"/api/graphs/{graph_id}/", expect=(200, 204))
    client.get(f"/api/graphs/{graph_id}/", expect=404)
    return graph_id


def test_flow_is_restored_and_only_a_superadmin_may_purge(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    name = f"e2e-ui-binned-flow-{unique_suffix()}"
    graph_id = binned_flow(user_client, name)

    row = open_recycle_bin_row(page, FLOWS_BIN_PATH, name)
    expect(row.get_by_test_id("recycle-bin-purge-button")).to_have_count(0)
    restore_row(page, row, name)

    assert user_client.get(f"/api/graphs/{graph_id}/").json()["name"] == name


def test_agent_is_restored(editor_page: Page, user_client: ApiClient, e2e_llm_config: dict) -> None:
    page = editor_page
    name = f"e2e-ui-binned-agent-{unique_suffix()}"
    agent_id = user_client.post(
        "/api/agent-definitions/", json={"name": name, "llm_config": e2e_llm_config["id"]}, expect=201
    ).json()["id"]
    user_client.delete(f"/api/agent-definitions/{agent_id}/", expect=(200, 204))
    user_client.get(f"/api/agent-definitions/{agent_id}/", expect=404)

    restore_from_recycle_bin(page, AGENTS_BIN_PATH, name)

    assert user_client.get(f"/api/agent-definitions/{agent_id}/").json()["name"] == name


def test_flow_restored_under_a_taken_name_is_renamed(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    name = f"e2e-ui-clash-{unique_suffix()}"
    graph_id = binned_flow(user_client, name)
    create_flow(user_client, name, start_end_flow_save_payload)

    restore_from_recycle_bin(page, FLOWS_BIN_PATH, name)

    # The lowest free " #N" from 2 makes the name unique again.
    assert user_client.get(f"/api/graphs/{graph_id}/").json()["name"] == f"{name} #2"
    page.goto("/flows")
    expect(page.locator("app-flow-card").filter(has=page.get_by_text(f"{name} #2", exact=True))).to_be_visible()
