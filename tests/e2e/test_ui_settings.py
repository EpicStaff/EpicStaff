"""Browser journeys for settings: quickstart, an LLM configuration, a secret.

The org already has a quickstart bundle (the `quickstart` fixture), so activating another one
asks whether to make it the default models; the journey confirms. Every step is checked on
the server through the API.

Dropdowns (`app-select`) carry the test id on their tag: the journeys click the trigger button
inside it, then pick the option by its test id and its text (the option is user data).
"""

import re

import pytest
from playwright.sync_api import Locator, Page, expect

from fixtures.llm import MOCK_LLM_BASE_URL_IN_STACK, Quickstart
from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.polling import poll
from helpers.redaction import register_secret

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30
# Dropdown options may carry a badge after the name ("OpenAI Recommended").
OPENAI_OPTION = re.compile(r"^open\s?ai(\s|$)", re.IGNORECASE)
# The model dialog's options put the badge right after the name with no space between
# ("OpenAIRecommended"), so an option is found by its exact name element instead.
OPENAI_PROVIDER = "OpenAI"
CATALOG_MODEL = "gpt-4o-mini"


def select_option(page: Page, name: str) -> Locator:
    """The open dropdown's option whose name is exactly `name`."""
    return page.get_by_test_id("select-option").filter(has=page.get_by_text(name, exact=True))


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
    page.get_by_test_id("quickstart-provider-select").get_by_test_id("select-trigger").click()
    page.get_by_test_id("select-option").filter(has_text=OPENAI_OPTION).click()
    page.get_by_test_id("quickstart-provider-key-input").locator("input").fill(
        register_secret(f"sk-e2e-ui-{unique_suffix()}")
    )
    # The page already offers "Update default models" for the previous bundle; confirming before
    # the activation has answered would make that older bundle the default.
    with page.expect_response(
        lambda response: response.url.endswith("/api/quickstart/") and response.request.method == "POST"
    ) as activation:
        page.get_by_test_id("quickstart-activate-button").locator("button").click()
    new_llm_config_id = activation.value.json()["configs"]["llm_config"]["id"]

    result_card = page.get_by_test_id("quickstart-result-card-updated")
    expect(result_card).to_be_visible(timeout=SAVE_TIMEOUT_SECONDS * 1000)
    result_card.get_by_test_id("quickstart-result-action-button").locator("button").click()
    confirmation = page.get_by_test_id("confirm-dialog")
    confirmation.get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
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
    page.get_by_test_id("ai-models-create-button").click()
    page.get_by_test_id("ai-models-create-menu-item-llm").click()
    dialog = page.get_by_test_id("model-config-dialog")
    dialog.get_by_test_id("model-config-name-input").locator("input").fill(name)
    dialog.get_by_test_id("model-config-provider-select").get_by_test_id("select-trigger").click()
    select_option(page, OPENAI_PROVIDER).click()
    dialog.get_by_test_id("model-config-model-select").get_by_test_id("select-trigger").click()
    page.get_by_test_id("select-search-input").fill(CATALOG_MODEL)
    select_option(page, CATALOG_MODEL).click()
    dialog.get_by_test_id("schema-form-field-base_url").locator("input").fill(MOCK_LLM_BASE_URL_IN_STACK)
    dialog.get_by_test_id("model-config-save-button").locator("button").click()

    [config] = poll(
        lambda: llm_configs_named(superadmin_client, name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"LLM config {name} to be created",
    )
    assert config["model_name"] == CATALOG_MODEL
    assert config["connection"] == {"base_url": MOCK_LLM_BASE_URL_IN_STACK}

    # The model sections start collapsed; a card's buttons exist only in an open section.
    page.get_by_test_id("ai-models-section-toggle-llm").click()
    page.get_by_test_id("llm-library-card").filter(has_text=name).get_by_test_id("llm-library-card-edit-button").click()
    edit_dialog = page.get_by_test_id("model-config-dialog")
    edit_dialog.get_by_test_id("model-config-name-input").locator("input").fill(new_name)
    edit_dialog.get_by_test_id("model-config-save-button").locator("button").click()
    poll(
        lambda: superadmin_client.get(f"/api/llm-configs/{config['id']}/").json(),
        lambda stored: stored["custom_name"] == new_name,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"LLM config {config['id']} to be renamed",
    )

    renamed_card = page.get_by_test_id("llm-library-card").filter(has_text=new_name)
    renamed_card.get_by_test_id("llm-library-card-delete-button").click()
    page.get_by_test_id("bulk-delete-dialog").get_by_test_id("bulk-delete-dialog-confirm-button").locator("button").click()
    expect(renamed_card).to_have_count(0)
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
    page.get_by_test_id("secrets-create-button").locator("button").click()
    dialog = page.get_by_test_id("secret-dialog")
    dialog.get_by_test_id("secret-name-input").locator("input").fill(name)
    dialog.get_by_test_id("secret-value-input").locator("textarea").fill(value)
    dialog.get_by_test_id("secret-create-button").locator("button").click()

    expect(page.get_by_text(name, exact=True)).to_be_visible()
    # The list shows a masked preview; the value itself never comes back to the page.
    assert value not in page.content()
    [secret] = secrets_named(superadmin_client, name)

    # Every row has the same delete button; searching leaves only this secret's row.
    page.get_by_test_id("secrets-search-input").locator("input").fill(name)
    page.get_by_test_id("secrets-delete-button").locator("button").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    expect(page.get_by_text(name, exact=True)).to_have_count(0)
    poll(
        lambda: secrets_named(superadmin_client, name),
        lambda found: not found,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"secret {secret['id']} to be deleted",
    )
