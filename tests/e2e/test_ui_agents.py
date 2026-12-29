"""Browser journeys for agents: create and edit an agent, duplicate (numbered copies) and delete one, label agents.

The agent page has no Save button: leaving a field (Enter or Tab) saves it. So every step is
confirmed on the server through the API, then the page is reloaded to see the stored values.
"""

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.polling import poll
from helpers.ui import (
    close_label_picker,
    create_label_in_picker,
    delete_label_in_filter,
    explorer_section,
    open_label_picker,
    open_section_filter,
)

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
    explorer_section(page, "agents").get_by_role("button", name="Add", exact=True).click()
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


def test_agents_are_labelled_filtered_and_unlabelled(
    editor_page: Page, user_client: ApiClient, e2e_llm_config: dict
) -> None:
    """Create a label on one agent, tick it on another, filter the list by it, delete it: the agents stay."""
    page = editor_page
    suffix = unique_suffix()
    label_name = f"e2e-agent-label-{suffix}"
    first_name = f"e2e-ui-agent-first-{suffix}"
    second_name = f"e2e-ui-agent-second-{suffix}"
    plain_name = f"e2e-ui-agent-plain-{suffix}"
    agent_ids = {
        name: user_client.post(
            "/api/agent-definitions/", json={"name": name, "llm_config": e2e_llm_config["id"]}, expect=201
        ).json()["id"]
        for name in (first_name, second_name, plain_name)
    }

    def stored_labels(agent_name: str) -> list[int]:
        return user_client.get(f"/api/agent-definitions/{agent_ids[agent_name]}/").json()["labels"]

    page.goto("/agents")
    # Create the label from the first agent's Labels field: the agent gets it.
    agent_tree_row(page, first_name).get_by_text(first_name, exact=True).click()
    expect(page.get_by_test_id("agents-name-input")).to_have_value(first_name)
    picker = open_label_picker(page)
    create_label_in_picker(picker, label_name)
    [label] = poll(
        lambda: [
            label
            for label in page_results(user_client.get("/api/agent-labels/", params={"name": label_name}).json())
            if label["name"] == label_name
        ],
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"agent label {label_name} to be created",
    )
    poll(
        lambda: stored_labels(first_name),
        lambda labels: labels == [label["id"]],
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"agent {first_name} to carry label {label_name}",
    )
    close_label_picker(page, picker)

    # Tick the existing label on the second agent.
    agent_tree_row(page, second_name).get_by_text(second_name, exact=True).click()
    expect(page.get_by_test_id("agents-name-input")).to_have_value(second_name)
    picker = open_label_picker(page)
    picker.get_by_role("checkbox", name=label_name).click()
    poll(
        lambda: stored_labels(second_name),
        lambda labels: labels == [label["id"]],
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"agent {second_name} to carry label {label_name}",
    )
    close_label_picker(page, picker)

    # Filter by the label: the agent without it leaves the list.
    expect(agent_tree_row(page, plain_name)).to_be_visible()
    label_filter = open_section_filter(page, "agents")
    label_filter.get_by_role("checkbox", name=label_name).click()
    expect(agent_tree_row(page, plain_name)).to_have_count(0)
    expect(agent_tree_row(page, first_name)).to_be_visible()
    expect(agent_tree_row(page, second_name)).to_be_visible()

    # Delete the label: the agents stay, without it, and nothing is filtered any more.
    delete_label_in_filter(page, label_filter, label_name)
    expect(agent_tree_row(page, plain_name)).to_be_visible()
    expect(agent_tree_row(page, first_name)).to_be_visible()
    user_client.get(f"/api/agent-labels/{label['id']}/", expect=404)
    assert stored_labels(first_name) == []
    assert stored_labels(second_name) == []
