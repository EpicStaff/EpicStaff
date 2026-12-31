"""Browser journeys for the AI models page: embedding and voice configurations, LLM settings.

The LLM add/rename/delete journey lives in test_ui_settings.py. Every UI step is confirmed on the
server through the API. Deletes on this page open the bulk delete dialog, not the shared confirm one.
"""

import re

import pytest
from playwright.sync_api import Locator, Page, expect

from fixtures.llm import MOCK_LLM_BASE_URL_IN_STACK
from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.polling import poll
from helpers.redaction import register_secret

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30
OPENAI_PROVIDER = "OpenAI"
LLM_MODEL = "gpt-4o-mini"
EMBEDDING_MODEL = "text-embedding-3-small"
# The catalog's temperature slider runs from 0 to 2.
TEMPERATURE_MAXIMUM = 2
TEMPERATURE_TO_STORE = 0.3
TEMPERATURE_ABOVE_MAXIMUM = "5"


def select_option(page: Page, name: str) -> Locator:
    """The open dropdown's option whose name is exactly `name` (a badge may follow it with no space)."""
    return page.get_by_test_id("select-option").filter(has=page.get_by_text(name, exact=True))


def configs_named(client: ApiClient, path: str, custom_name: str) -> list[dict]:
    configs = page_results(client.get(path, params={"limit": 1000}).json())
    return [config for config in configs if config["custom_name"] == custom_name]


def library_card(page: Page, name: str) -> Locator:
    return page.get_by_test_id("llm-library-card").filter(has_text=name)


def delete_from_card(page: Page, card: Locator) -> None:
    """Delete a library card and confirm in the bulk delete dialog; wait until the card is gone."""
    card.get_by_test_id("llm-library-card-delete-button").click()
    confirm_button = page.get_by_test_id("bulk-delete-dialog").get_by_test_id("bulk-delete-dialog-confirm-button")
    confirm_button.locator("button").click()
    expect(card).to_have_count(0)


def test_embedding_configuration_is_added_renamed_and_deleted(editor_page: Page, superadmin_client: ApiClient) -> None:
    page = editor_page
    suffix = unique_suffix()
    name = f"e2e-ui-embedding-{suffix}"
    new_name = f"e2e-ui-embedding-renamed-{suffix}"
    secret_name = f"e2e_ui_embedding_key_{suffix}"
    # An embedding configuration needs a provider key: the dialog picks one of the org's secrets.
    secret = superadmin_client.post(
        "/api/secrets/",
        json={"name": secret_name, "value": register_secret(f"e2e-ui-embedding-key-{suffix}")},
        expect=201,
    ).json()
    path = "/api/embedding-configs/"

    page.goto("/settings/ai-models")
    page.get_by_test_id("ai-models-create-button").click()
    page.get_by_test_id("ai-models-create-menu-item-embedding").click()
    dialog = page.get_by_test_id("model-config-dialog")
    dialog.get_by_test_id("model-config-name-input").locator("input").fill(name)
    dialog.get_by_test_id("model-config-provider-select").get_by_test_id("select-trigger").click()
    select_option(page, OPENAI_PROVIDER).click()
    dialog.get_by_test_id("model-config-model-select").get_by_test_id("select-trigger").click()
    page.get_by_test_id("select-search-input").fill(EMBEDDING_MODEL)
    select_option(page, EMBEDDING_MODEL).click()
    dialog.get_by_test_id("model-config-secret-select").get_by_test_id("select-trigger").click()
    select_option(page, secret_name).click()
    dialog.get_by_test_id("schema-form-field-base_url").locator("input").fill(MOCK_LLM_BASE_URL_IN_STACK)
    dialog.get_by_test_id("model-config-save-button").locator("button").click()

    [config] = poll(
        lambda: configs_named(superadmin_client, path, name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"embedding config {name} to be created",
    )
    assert config["model_name"] == EMBEDDING_MODEL
    assert config["api_key_secret_id"] == secret["id"]
    assert config["connection"] == {"base_url": MOCK_LLM_BASE_URL_IN_STACK}

    # The model sections start collapsed; a card's buttons exist only in an open section.
    page.get_by_test_id("ai-models-section-toggle-embedding").click()
    library_card(page, name).get_by_test_id("llm-library-card-edit-button").click()
    edit_dialog = page.get_by_test_id("model-config-dialog")
    edit_dialog.get_by_test_id("model-config-name-input").locator("input").fill(new_name)
    edit_dialog.get_by_test_id("model-config-save-button").locator("button").click()
    poll(
        lambda: superadmin_client.get(f"{path}{config['id']}/").json(),
        lambda stored: stored["custom_name"] == new_name,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"embedding config {config['id']} to be renamed",
    )

    delete_from_card(page, library_card(page, new_name))
    poll(
        lambda: configs_named(superadmin_client, path, new_name),
        lambda found: not found,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"embedding config {new_name} to be deleted",
    )


def test_voice_configuration_is_added_renamed_and_deleted(editor_page: Page, superadmin_client: ApiClient) -> None:
    page = editor_page
    suffix = unique_suffix()
    name = f"e2e-ui-voice-{suffix}"
    new_name = f"e2e-ui-voice-renamed-{suffix}"
    path = "/api/openai-realtime-configs/"

    page.goto("/settings/ai-models")
    page.get_by_test_id("ai-models-create-button").click()
    page.get_by_test_id("ai-models-create-menu-item-voice").click()
    # The dialog opens on OpenAI with its default realtime model and needs no provider key to save.
    dialog = page.get_by_test_id("realtime-config-dialog")
    # The default comes from the server, and Save does nothing until it is chosen.
    expect(dialog.get_by_test_id("realtime-config-model-name-select")).to_contain_text("gpt-realtime")
    dialog.get_by_test_id("realtime-config-name-input").locator("input").fill(name)
    dialog.get_by_test_id("realtime-config-base-url-input").locator("input").fill(MOCK_LLM_BASE_URL_IN_STACK)
    dialog.get_by_test_id("realtime-config-save-button").locator("button").click()

    [config] = poll(
        lambda: configs_named(superadmin_client, path, name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"voice config {name} to be created",
    )
    assert config["base_url"] == MOCK_LLM_BASE_URL_IN_STACK

    page.get_by_test_id("ai-models-section-toggle-voice").click()
    library_card(page, name).get_by_test_id("llm-library-card-edit-button").click()
    edit_dialog = page.get_by_test_id("realtime-config-dialog")
    edit_dialog.get_by_test_id("realtime-config-name-input").locator("input").fill(new_name)
    edit_dialog.get_by_test_id("realtime-config-save-button").locator("button").click()
    poll(
        lambda: superadmin_client.get(f"{path}{config['id']}/").json(),
        lambda stored: stored["custom_name"] == new_name,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"voice config {config['id']} to be renamed",
    )

    delete_from_card(page, library_card(page, new_name))
    poll(
        lambda: configs_named(superadmin_client, path, new_name),
        lambda found: not found,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"voice config {new_name} to be deleted",
    )


def test_llm_configuration_setting_is_clamped_and_stored(editor_page: Page, superadmin_client: ApiClient) -> None:
    page = editor_page
    name = f"e2e-ui-llm-settings-{unique_suffix()}"
    path = "/api/llm-configs/"

    page.goto("/settings/ai-models")
    page.get_by_test_id("ai-models-create-button").click()
    page.get_by_test_id("ai-models-create-menu-item-llm").click()
    dialog = page.get_by_test_id("model-config-dialog")
    dialog.get_by_test_id("model-config-name-input").locator("input").fill(name)
    dialog.get_by_test_id("model-config-provider-select").get_by_test_id("select-trigger").click()
    select_option(page, OPENAI_PROVIDER).click()
    dialog.get_by_test_id("model-config-model-select").get_by_test_id("select-trigger").click()
    page.get_by_test_id("select-search-input").fill(LLM_MODEL)
    select_option(page, LLM_MODEL).click()
    dialog.get_by_test_id("schema-form-field-base_url").locator("input").fill(MOCK_LLM_BASE_URL_IN_STACK)

    # The slider's number box keeps the value inside the catalog's range itself: a value above the
    # maximum is pulled back to it, with no error shown and Save still enabled. The box is left
    # with Tab: Enter anywhere in this dialog saves it.
    temperature = dialog.get_by_test_id("schema-form-field-temperature").locator('input[type="text"]')
    expect(temperature).to_be_visible()
    temperature.fill(TEMPERATURE_ABOVE_MAXIMUM)
    temperature.press("Tab")
    expect(temperature).to_have_value(re.compile(rf"^{TEMPERATURE_MAXIMUM}(\.0+)?$"))
    save_button = dialog.get_by_test_id("model-config-save-button").locator("button")
    expect(save_button).to_be_enabled()

    temperature.fill(str(TEMPERATURE_TO_STORE))
    temperature.press("Tab")
    expect(temperature).to_have_value(re.compile(rf"^{TEMPERATURE_TO_STORE}0*$"))
    save_button.click()

    [config] = poll(
        lambda: configs_named(superadmin_client, path, name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"LLM config {name} to be created",
    )
    assert config["parameters"]["temperature"] == TEMPERATURE_TO_STORE

    # Reopened, the dialog shows the stored value.
    page.get_by_test_id("ai-models-section-toggle-llm").click()
    library_card(page, name).get_by_test_id("llm-library-card-edit-button").click()
    edit_temperature = (
        page.get_by_test_id("model-config-dialog")
        .get_by_test_id("schema-form-field-temperature")
        .locator('input[type="text"]')
    )
    expect(edit_temperature).to_have_value(re.compile(rf"^{TEMPERATURE_TO_STORE}0*$"))
