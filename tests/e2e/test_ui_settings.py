"""Browser journeys for settings: quickstart, an LLM configuration, a secret.

The org already has a quickstart bundle (the `quickstart` fixture), so activating another one
asks whether to make it the default models; the journey confirms. Every step is checked on
the server through the API.

Dropdowns (`app-select`) here have no accessible label of their own: their trigger buttons are
named by their placeholder or current value, so the journeys find them that way.
"""

import re

import pytest
from playwright.sync_api import Page, expect

from fixtures.llm import MOCK_LLM_BASE_URL_IN_STACK, Quickstart
from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.polling import poll
from helpers.redaction import register_secret

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30
# Dropdown options may carry a badge after the name ("OpenAI Recommended").
OPENAI_OPTION = re.compile(r"^open\s?ai(\s|$)", re.IGNORECASE)
CATALOG_MODEL = "gpt-4o-mini"
CATALOG_MODEL_OPTION = re.compile(rf"^{re.escape(CATALOG_MODEL)}(\s|$)")


def llm_configs_named(client: ApiClient, custom_name: str) -> list[dict]:
    configs = page_results(client.get("/api/llm-configs/", params={"limit": 1000}).json())
    return [config for config in configs if config["custom_name"] == custom_name]


def secrets_named(client: ApiClient, name: str) -> list[dict]:
    secrets = page_results(client.get("/api/secrets/", params={"limit": 1000}).json())
    return [secret for secret in secrets if secret["name"] == name]


def test_quickstart_is_activated_and_made_the_default(
    editor_page: Page, superadmin_client: ApiClient, quickstart: Quickstart
) -> None:
    page = editor_page
    defaults_before = superadmin_client.get("/api/default-models/").json()
    try:
        # `quickstart` makes the org's previous bundle, so the page offers to replace it.
        quickstart_journey(page, superadmin_client)
    finally:
        # The journey changes the org's default models; later journeys must not depend on order.
        superadmin_client.put("/api/default-models/", json=defaults_before)


def quickstart_journey(page: Page, superadmin_client: ApiClient) -> None:
    page.goto("/settings/quickstart")
    page.get_by_role("button", name=re.compile(r"^Recommended Provider")).click()
    page.get_by_role("button", name=OPENAI_OPTION).click()
    page.get_by_label("Provider key", exact=True).fill(register_secret(f"sk-e2e-ui-{unique_suffix()}"))
    # The page already offers "Update default models" for the previous bundle; confirming before
    # the activation has answered would make that older bundle the default.
    with page.expect_response(
        lambda response: response.url.endswith("/api/quickstart/") and response.request.method == "POST"
    ) as activation:
        page.get_by_role("button", name="Activate").click()
    new_llm_config_id = activation.value.json()["configs"]["llm_config"]["id"]

    expect(page.get_by_text("Update default models?")).to_be_visible(timeout=SAVE_TIMEOUT_SECONDS * 1000)
    page.get_by_role("button", name="Update default models").click()
    confirmation = page.get_by_role("dialog", name="Are you sure?")
    confirmation.get_by_role("button", name="Confirm").click()
    expect(confirmation).to_have_count(0)
    # The page's success message is short-lived; the org's default models are what changed.
    poll(
        lambda: superadmin_client.get("/api/default-models/").json()["agent_llm_config"],
        lambda default_llm: default_llm == new_llm_config_id,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe="the default agent LLM to become the new quickstart config",
    )


def test_llm_configuration_is_added_renamed_and_deleted(editor_page: Page, superadmin_client: ApiClient) -> None:
    page = editor_page
    name = f"e2e-ui-llm-{unique_suffix()}"
    new_name = f"e2e-ui-llm-renamed-{unique_suffix()}"

    page.goto("/settings/ai-models")
    page.get_by_role("button", name="Create model").click()
    page.get_by_role("menuitem", name="LLM", exact=True).click()
    dialog = page.get_by_role("dialog").filter(has=page.get_by_role("heading", name="Add LLM Configuration"))
    dialog.get_by_label("Configuration Name").fill(name)
    dialog.get_by_role("button", name="Select a provider").click()
    page.get_by_role("button", name=OPENAI_OPTION).click()
    dialog.get_by_role("button", name="Select a model").click()
    page.get_by_placeholder("Search models...").fill(CATALOG_MODEL)
    page.get_by_role("button", name=CATALOG_MODEL_OPTION).click()
    dialog.get_by_label("Base URL").fill(MOCK_LLM_BASE_URL_IN_STACK)
    dialog.get_by_role("button", name="Create configuration").click()

    [config] = poll(
        lambda: llm_configs_named(superadmin_client, name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"LLM config {name} to be created",
    )
    assert config["model_name"] == CATALOG_MODEL
    assert config["connection"] == {"base_url": MOCK_LLM_BASE_URL_IN_STACK}

    # The model sections start collapsed; a card's buttons exist only in an open section.
    page.get_by_role("button", name=re.compile(r"^LLM\s+\d")).click()
    page.get_by_role("button", name=f"Edit {name}").click()
    edit_dialog = page.get_by_role("dialog").filter(has=page.get_by_role("heading", name="Edit LLM Configuration"))
    edit_dialog.get_by_label("Configuration Name").fill(new_name)
    edit_dialog.get_by_role("button", name="Save changes").click()
    poll(
        lambda: superadmin_client.get(f"/api/llm-configs/{config['id']}/").json(),
        lambda stored: stored["custom_name"] == new_name,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"LLM config {config['id']} to be renamed",
    )

    page.get_by_role("button", name=f"Delete {new_name}").click()
    page.get_by_role("dialog").get_by_role("button", name="Delete").click()
    expect(page.get_by_role("button", name=f"Edit {new_name}")).to_have_count(0)
    poll(
        lambda: llm_configs_named(superadmin_client, new_name),
        lambda found: not found,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"LLM config {new_name} to be deleted",
    )


def test_secret_is_added_never_shown_and_deleted(editor_page: Page, superadmin_client: ApiClient) -> None:
    page = editor_page
    name = f"e2e_ui_secret_{unique_suffix()}"
    value = register_secret(f"e2e-ui-secret-value-{unique_suffix()}")

    page.goto("/settings/secrets")
    page.get_by_role("button", name="Create secret").click()
    dialog = page.get_by_role("dialog").filter(has_text="Create secret")
    dialog.get_by_label("Name", exact=True).fill(name)
    dialog.get_by_role("textbox", name="Value").fill(value)
    dialog.get_by_role("button", name="Create secret").click()

    expect(page.get_by_text(name, exact=True)).to_be_visible()
    # The list shows a masked preview; the value itself never comes back to the page.
    assert value not in page.content()
    [secret] = secrets_named(superadmin_client, name)

    # Every row has the same "Delete secret" button; searching leaves only this secret's row.
    page.get_by_role("textbox", name="Search secret...").fill(name)
    page.get_by_role("button", name="Delete secret").click()
    page.get_by_role("dialog").get_by_role("button", name="Delete").click()
    expect(page.get_by_text(name, exact=True)).to_have_count(0)
    poll(
        lambda: secrets_named(superadmin_client, name),
        lambda found: not found,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"secret {secret['id']} to be deleted",
    )
