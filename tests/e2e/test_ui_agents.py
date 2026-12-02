"""Browser journeys for agents: create and edit an agent, duplicate and delete one.

The agent page has no Save button: leaving a field (Enter or Tab) saves it. So every step is
confirmed on the server through the API, then the page is reloaded to see the stored values.
"""

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.polling import poll

pytestmark = pytest.mark.ui

# Fields save on blur; a PATCH answers in well under a second, the budget covers a busy stack.
SAVE_TIMEOUT_SECONDS = 30


def agents_named(client: ApiClient, name_prefix: str) -> list[dict]:
    agents = page_results(client.get("/api/agent-definitions/", params={"limit": 1000}).json())
    return [agent for agent in agents if agent["name"].startswith(name_prefix)]


def agent_tree_row(page: Page, agent_name: str) -> Locator:
    """The agent's row in the explorer tree, found by its exact name."""
    return page.locator("app-tree-node").filter(has=page.get_by_text(agent_name, exact=True))


def test_agent_is_created_and_edited(editor_page: Page, user_client: ApiClient, e2e_llm_config: dict) -> None:
    page = editor_page
    agent_name = f"e2e-ui-agent-{unique_suffix()}"
    about = f"Answers questions about {unique_suffix()}."

    page.goto("/agents")
    page.get_by_test_id("agents-create-button").locator("button").click()
    page.get_by_test_id("agents-name-input").fill(agent_name)
    page.get_by_test_id("agents-name-input").press("Enter")
    [agent] = poll(
        lambda: agents_named(user_client, agent_name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"agent {agent_name} to be created",
    )

    page.get_by_test_id("agents-llm-selector").locator("button").first.click()
    search = page.get_by_test_id("llm-model-selector-search-input")
    search.fill(e2e_llm_config["custom_name"])
    page.get_by_test_id("llm-model-selector-option").filter(has_text=e2e_llm_config["custom_name"]).click()
    # Typing before the LLM save has answered can lose the text: the answer refreshes the form.
    poll(
        lambda: user_client.get(f"/api/agent-definitions/{agent['id']}/").json(),
        lambda stored: stored["llm_config"] == e2e_llm_config["id"],
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"agent {agent['id']} to store its LLM config",
    )
    page.get_by_test_id("agents-description-input").fill(about)
    page.get_by_test_id("agents-description-input").press("Tab")
    poll(
        lambda: user_client.get(f"/api/agent-definitions/{agent['id']}/").json(),
        lambda stored: stored["description"] == about,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"agent {agent['id']} to store its description",
    )

    page.reload()
    agent_tree_row(page, agent_name).get_by_text(agent_name, exact=True).click()
    expect(page.get_by_test_id("agents-name-input")).to_have_value(agent_name)
    expect(page.get_by_test_id("agents-description-input")).to_have_value(about)


def test_agent_is_duplicated_and_deleted(editor_page: Page, user_client: ApiClient, e2e_llm_config: dict) -> None:
    page = editor_page
    agent_name = f"e2e-ui-agent-copy-{unique_suffix()}"
    agent_id = user_client.post(
        "/api/agent-definitions/", json={"name": agent_name, "llm_config": e2e_llm_config["id"]}, expect=201
    ).json()["id"]

    page.goto("/agents")
    agent_tree_row(page, agent_name).get_by_test_id("agents-tree-agent-menu-button").click()
    page.get_by_test_id("agents-explorer-menu-item-duplicate").click()
    poll(
        lambda: agents_named(user_client, agent_name),
        lambda found: len(found) == 2,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"agent {agent_name} to be duplicated",
    )

    agent_tree_row(page, agent_name).get_by_test_id("agents-tree-agent-menu-button").click()
    page.get_by_test_id("agents-explorer-menu-item-delete").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").click()
    expect(agent_tree_row(page, agent_name)).to_have_count(0)
    user_client.get(f"/api/agent-definitions/{agent_id}/", expect=404)
