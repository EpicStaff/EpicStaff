"""The trigger config id and the config set message Django and the webhook service share."""

import pytest
from pydantic import ValidationError
from shared.models.webhook_triggers import (
    WebhookConfigData,
    WebhookTriggerConfigData,
    parse_trigger_config_id,
    trigger_config_id,
)

PUBLIC_ID = "0123456789abcdef0123456789abcdef"


def test_a_config_id_names_the_organization_and_the_path():
    assert trigger_config_id(7, "orders") == "7:orders"


def test_a_trigger_config_is_served_under_the_id_the_builder_gives():
    config = WebhookTriggerConfigData(path="orders", org_id=7, public_id=PUBLIC_ID)

    assert config.config_id == "7:orders"


@pytest.mark.parametrize(
    ("org_id", "path"),
    [(7, "orders"), (1, "a"), (10, "b"), (123456789, "my-hook_2"), (7, "orders:extra")],
)
def test_a_built_config_id_parses_back_to_its_organization_and_path(org_id, path):
    assert parse_trigger_config_id(trigger_config_id(org_id, path)) == (org_id, path)


@pytest.mark.parametrize(
    "config_id",
    [
        "direct:7:orders",
        "ngrok:7:orders",
        "7",
        "",
        ":orders",
        "x:orders",
        " 7:orders",
        "7 :orders",
        "+7:orders",
        "-7:orders",
        "7:",
        # trigger_config_id never writes a leading zero, and organization ids start at 1.
        "07:orders",
        "00:orders",
        "0:orders",
        # Arabic-Indic seven: a digit to str.isdigit, but not an ASCII one.
        "٧:orders",
        # Superscript two: int() refuses it although str.isdigit accepts it.
        "²:orders",
    ],
)
def test_an_id_not_built_by_trigger_config_id_is_refused(config_id):
    assert parse_trigger_config_id(config_id) is None


def test_a_config_set_message_round_trips():
    config_set = WebhookConfigData(
        triggers=[WebhookTriggerConfigData(path="orders", org_id=7, public_id=PUBLIC_ID)]
    )

    parsed = WebhookConfigData.model_validate_json(config_set.model_dump_json())

    assert [config.config_id for config in parsed.triggers] == ["7:orders"]


@pytest.mark.parametrize(
    "message",
    [
        # The shape published before the provider layer was removed.
        {"direct_configs": [{"name": "orders", "org_id": 7, "public_id": PUBLIC_ID}]},
        {},
    ],
)
def test_a_message_without_triggers_is_refused_rather_than_read_as_an_empty_set(message):
    with pytest.raises(ValidationError):
        WebhookConfigData.model_validate(message)


@pytest.mark.parametrize(
    "trigger",
    [
        {"path": "orders", "public_id": PUBLIC_ID},
        {"path": "orders", "org_id": None, "public_id": PUBLIC_ID},
        {"name": "orders", "org_id": 7, "public_id": PUBLIC_ID},
    ],
)
def test_a_trigger_without_an_organization_or_a_path_is_refused(trigger):
    with pytest.raises(ValidationError):
        WebhookConfigData.model_validate({"triggers": [trigger]})
