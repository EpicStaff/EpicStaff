"""Browser journeys for agents: create and edit an agent, duplicate (numbered copies) and delete one, group agents.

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
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(agent_tree_row(page, agent_name)).to_have_count(0)
    user_client.get(f"/api/agent-definitions/{agent_id}/", expect=404)


# What a copy keeps from its source: the settings a user set, not the id, name or author.
COPIED_FIELDS = ("description", "instruction_list", "llm_config", "max_iter", "default_temperature")


def agent_by_name(client: ApiClient, agent_name: str) -> list[dict]:
    return [agent for agent in agents_named(client, agent_name) if agent["name"] == agent_name]


def test_agent_copies_are_numbered_and_keep_settings(
    editor_page: Page, user_client: ApiClient, e2e_llm_config: dict
) -> None:
    page = editor_page
    agent_name = f"e2e-ui-agent-numbered-{unique_suffix()}"
    source = user_client.post(
        "/api/agent-definitions/",
        json={
            "name": agent_name,
            "description": "Source of the copies.",
            "instruction_list": [{"name": "main", "content": "Answer briefly."}],
            "llm_config": e2e_llm_config["id"],
            "max_iter": 7,
        },
        expect=201,
    ).json()

    page.goto("/agents")
    for copy_name in (f"{agent_name} #2", f"{agent_name} #3"):
        agent_tree_row(page, agent_name).get_by_test_id("agents-tree-agent-menu-button").click()
        page.get_by_test_id("agents-explorer-menu-item-duplicate").click()
        [copy] = poll(
            lambda: agent_by_name(user_client, copy_name),
            lambda found: len(found) == 1,
            timeout=SAVE_TIMEOUT_SECONDS,
            describe=f"agent {copy_name} to be created",
        )
        expect(agent_tree_row(page, copy_name)).to_be_visible()
        for field in COPIED_FIELDS:
            assert copy[field] == source[field], field
    # The source keeps its own name.
    assert len(agent_by_name(user_client, agent_name)) == 1


def test_agent_is_grouped_and_ungrouped(editor_page: Page, user_client: ApiClient, e2e_llm_config: dict) -> None:
    """Agents have groups (the agent labels), not label filters: create one, move agents in, remove it."""
    page = editor_page
    suffix = unique_suffix()
    group_name = f"e2e-group-{suffix}"
    first_name = f"e2e-ui-agent-first-{suffix}"
    second_name = f"e2e-ui-agent-second-{suffix}"
    agent_ids = {
        name: user_client.post(
            "/api/agent-definitions/", json={"name": name, "llm_config": e2e_llm_config["id"]}, expect=201
        ).json()["id"]
        for name in (first_name, second_name)
    }

    def stored_group(agent_name: str) -> int | None:
        return user_client.get(f"/api/agent-definitions/{agent_ids[agent_name]}/").json()["group"]

    group_header = page.get_by_test_id("agents-group-header").filter(has_text=group_name)
    page.goto("/agents")
    # Create the group from the first agent's menu: the agent moves into it.
    agent_tree_row(page, first_name).get_by_test_id("agents-tree-agent-menu-button").click()
    page.get_by_test_id("agents-explorer-menu-item-new-group").click()
    group_input = page.get_by_test_id("agents-new-group-input")
    group_input.fill(group_name)
    group_input.press("Enter")
    [group] = poll(
        lambda: [
            group
            for group in page_results(user_client.get("/api/agent-labels/", params={"name": group_name}).json())
            if group["name"] == group_name
        ],
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"group {group_name} to be created",
    )
    poll(
        lambda: stored_group(first_name),
        lambda stored: stored == group["id"],
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"agent {first_name} to join group {group_name}",
    )
    expect(group_header).to_be_visible()

    # Move the second agent in through "Move to group".
    agent_tree_row(page, second_name).get_by_test_id("agents-tree-agent-menu-button").click()
    page.get_by_test_id("agents-explorer-menu-item-move-to-group").click()
    page.get_by_test_id(f"agents-explorer-menu-item-move-to-group:{group['id']}").click()
    poll(
        lambda: stored_group(second_name),
        lambda stored: stored == group["id"],
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"agent {second_name} to join group {group_name}",
    )

    # Remove the group ("Ungroup"): the agents stay, without a group. The header shows its
    # actions only while the pointer is over it.
    group_header.hover()
    group_header.get_by_test_id("agents-group-menu-button").click()
    page.get_by_test_id("agents-explorer-menu-item-delete-group").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(group_header).to_have_count(0)
    poll(
        lambda: (stored_group(first_name), stored_group(second_name)),
        lambda groups: groups == (None, None),
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"agents to leave group {group_name}",
    )
    user_client.get(f"/api/agent-labels/{group['id']}/", expect=404)
    expect(agent_tree_row(page, first_name)).to_be_visible()
