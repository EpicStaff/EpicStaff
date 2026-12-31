"""What the webhook service and Telegram get from triggers imported with the names of their secrets.

A placeholder's value is known to everyone, so no trigger may accept it and no bot is
registered with it; the real value, set later, reaches both. Telegram is called only once
the import has committed, and never for a paste, whose nodes are not saved.

Only Redis and Telegram's HTTP API are replaced.
"""

import json
from unittest.mock import MagicMock

import pytest
from django.urls import reverse
from src.shared.models import TRIGGER_CONFIG_CHANNEL

from import_export.enums import EntityType
from import_export.registry import entity_registry
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import Graph, Secret, TelegramTriggerNode, WebhookTrigger
from tables.services.redis_service import RedisService
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.import_export_tests.linked_secret_sites import (  # noqa: F401  -- fixtures
    LINKED_NAME,
    TELEGRAM_AUTH_SITE,
    TELEGRAM_NODE_SITE,
    WEBHOOK_AUTH_SITE,
    linkable_secret,
    telegram_api,
    telegram_node,
    trigger_with_auth,
)
from tests.import_export_tests.secret_marker_sites import export_flow, import_flow, paste_nodes
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.sealed_values import open_sealed

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("server_with_public_https", "redis_client", "telegram_api"),
]

PUBLIC_BASE_URL = "https://staff.example.com"
TELEGRAM_TOKEN = "AcmeTelegramToken-0123456789-0123456789"
BOT_KEY = "111:acme-bot-token"
NEW_TELEGRAM_TOKEN = "NewTelegramToken-0123456789-0123456789"
NEW_BOT_KEY = "222:new-bot-token"


@pytest.fixture
def redis_client(monkeypatch):
    client = MagicMock()
    client.publish.return_value = 1
    monkeypatch.setattr(RedisService(), "_redis_client", client)
    return client


@pytest.fixture
def admin_client(org_client_as, admin_acme, acme):
    return org_client_as(admin_acme, acme)


def _change_value(client, secret: Secret, value: str) -> None:
    response = client.put(f"/api/secrets/{secret.pk}/value/", {"value": value}, format="json")
    assert response.status_code == 200, response.content


def _created_secret(response, org) -> Secret:
    """The one placeholder the import of `response` created."""
    assert response.status_code == 200, response.content
    created = response.data.get("Secret", {}).get("created", {}).get("items", [])
    assert len(created) == 1, created
    return Secret.objects.get(org=org, pk=created[0]["id"], is_placeholder=True)


def _callback_url(trigger: WebhookTrigger) -> str:
    return f"{PUBLIC_BASE_URL}/webhooks/{trigger.public_id.hex}/{trigger.path}/"


# ── the webhook service ──────────────────────────────────────────────────────


def _published_auth(redis_client, org) -> dict | None:
    """The auth of `org`'s only trigger in the config last sent to the webhook service."""
    configs = [
        json.loads(call.kwargs["message"])
        for call in redis_client.publish.call_args_list
        if call.kwargs.get("channel") == TRIGGER_CONFIG_CHANNEL
    ]
    [trigger] = [entry for entry in configs[-1]["triggers"] if entry["org_id"] == org.id]
    return trigger["auth"]


@pytest.mark.parametrize(
    ("trigger_site", "header_name"),
    [
        pytest.param(WEBHOOK_AUTH_SITE, "EPICSTAFF_API_KEY", id="webhook"),
        pytest.param(TELEGRAM_AUTH_SITE, "X-Telegram-Bot-Api-Secret-Token", id="telegram"),
    ],
)
def test_the_webhook_service_gets_no_secret_to_accept_until_the_placeholder_has_a_real_value(
    admin_client,
    acme,
    beta,
    redis_client,
    django_capture_on_commit_callbacks,
    trigger_site,
    header_name,
):
    """Auth without a secret makes it answer 401 to every request, the placeholder's value included."""
    export_data = trigger_site.file(beta, linkable_secret(beta))

    with django_capture_on_commit_callbacks(execute=True):
        imported = import_flow(admin_client, export_data)

    placeholder = _created_secret(imported, acme)
    assert _published_auth(redis_client, acme) == {
        "kind": trigger_site.auth_kind,
        "header_name": header_name,
        "secret": None,
    }

    with django_capture_on_commit_callbacks(execute=True):
        _change_value(admin_client, placeholder, NEW_TELEGRAM_TOKEN)

    assert open_sealed(_published_auth(redis_client, acme)["secret"]) == NEW_TELEGRAM_TOKEN


# ── Telegram ─────────────────────────────────────────────────────────────────


@pytest.fixture
def bot_node(beta, telegram_api) -> TelegramTriggerNode:
    """Beta's Telegram node: its bot key is TG_BOT, its trigger's Telegram secret TG_AUTH."""
    trigger = trigger_with_auth(beta, "telegram", linkable_secret(beta, "TG_AUTH"), path="tg-path")
    node = telegram_node(beta, linkable_secret(beta, "TG_BOT", "999:beta-bot"), trigger=trigger)
    telegram_api.forget_calls()
    return node


def test_an_imported_bot_is_registered_only_once_the_import_has_committed(
    admin_client, acme, bot_node, telegram_api, django_capture_on_commit_callbacks
):
    linkable_secret(acme, "TG_AUTH", TELEGRAM_TOKEN)
    linkable_secret(acme, "TG_BOT", BOT_KEY)
    export_data = export_flow(bot_node.graph)

    with django_capture_on_commit_callbacks(execute=True):
        response = import_flow(admin_client, export_data)
        assert response.status_code == 200, response.content
        assert telegram_api.calls == []

    trigger = WebhookTrigger.objects.get(org=acme)
    assert telegram_api.set_webhook_requests == [
        (BOT_KEY, {"url": _callback_url(trigger), "secret_token": TELEGRAM_TOKEN})
    ]


def test_a_pasted_bot_is_never_registered(
    admin_client, acme, bot_node, telegram_api, django_capture_on_commit_callbacks
):
    linkable_secret(acme, "TG_AUTH", TELEGRAM_TOKEN)
    bot_key = linkable_secret(acme, "TG_BOT", BOT_KEY)
    target = Graph.objects.create(name="Paste target", org=acme)
    copied = GraphPartialExportService(entity_registry).export(
        [NodeRef(entity_type=EntityType.TELEGRAM_TRIGGER_NODE, node_id=bot_node.id)],
        org_id=bot_node.graph.org_id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )

    with django_capture_on_commit_callbacks(execute=True):
        response = paste_nodes(admin_client, target, copied.data)

    assert response.status_code == 200, response.content
    # The paste did bring a node ready to register.
    [pasted] = response.data["content"]["telegram_trigger_node_list"]
    assert pasted["telegram_bot_api_key_secret_id"] == bot_key.pk
    assert WebhookTrigger.objects.get(org=acme).auth.secret.name == "TG_AUTH"
    assert telegram_api.calls == []


@pytest.mark.parametrize(
    ("live", "new_value", "registered_bot", "registered_token"),
    [
        pytest.param(
            ("TG_AUTH", TELEGRAM_TOKEN), NEW_BOT_KEY, NEW_BOT_KEY, TELEGRAM_TOKEN, id="bot-key"
        ),
        pytest.param(
            ("TG_BOT", BOT_KEY),
            NEW_TELEGRAM_TOKEN,
            BOT_KEY,
            NEW_TELEGRAM_TOKEN,
            id="trigger-secret",
        ),
    ],
)
def test_a_bot_with_a_placeholder_is_registered_when_the_placeholder_gets_its_real_value(
    admin_client,
    acme,
    bot_node,
    telegram_api,
    django_capture_on_commit_callbacks,
    live,
    new_value,
    registered_bot,
    registered_token,
):
    """Each case names what is the placeholder; `live` is the other secret, which Acme has."""
    linkable_secret(acme, *live)
    export_data = export_flow(bot_node.graph)

    with django_capture_on_commit_callbacks(execute=True):
        imported = import_flow(admin_client, export_data)

    placeholder = _created_secret(imported, acme)
    assert telegram_api.set_webhook_requests == []
    node = TelegramTriggerNode.objects.get(graph__org=acme)
    webhook_info = admin_client.get(reverse("telegramtriggernode-webhook-info", args=[node.id]))
    assert webhook_info.status_code == 200, webhook_info.content
    assert webhook_info.json()["registration_blocker"]["code"] == "secret_needs_value"

    with django_capture_on_commit_callbacks(execute=True):
        _change_value(admin_client, placeholder, new_value)

    assert telegram_api.set_webhook_requests == [
        (
            registered_bot,
            {"url": _callback_url(node.webhook_trigger), "secret_token": registered_token},
        )
    ]


def _replace_flow(client, export_data: dict):
    return client.post(
        reverse("graphs-import-entity"),
        {
            "file": data_to_json_file(data=export_data, filename="export.json"),
            "preserve_uuids": True,
            "replace_existing": True,
        },
        format="multipart",
    )


def test_replacing_a_flow_takes_the_named_bot_key_and_keeps_the_old_one_of_a_node_naming_none(
    admin_client, acme, telegram_api, django_capture_on_commit_callbacks
):
    flow = Graph.objects.create(name="Bot flow", org=acme)
    triggers = {}
    for path in ("named-path", "unnamed-path"):
        triggers[path] = trigger_with_auth(
            acme, "telegram", linkable_secret(acme, f"AUTH-{path}"), path=path
        )
        TelegramTriggerNode.objects.create(
            graph=flow,
            node_name=f"Bot of {path}",
            webhook_trigger=triggers[path],
            telegram_bot_api_key_secret=linkable_secret(acme, f"BOT-{path}", f"111:{path}"),
        )
    new_key = linkable_secret(acme, LINKED_NAME, NEW_BOT_KEY)
    export_data = export_flow(flow)
    for node in export_data[EntityType.GRAPH][0]["nodes"]:
        is_named = node["webhook_trigger"] == triggers["named-path"].id
        node["telegram_bot_api_key_secret_name"] = LINKED_NAME if is_named else None
    telegram_api.forget_calls()

    with django_capture_on_commit_callbacks(execute=True):
        response = _replace_flow(admin_client, export_data)
        assert response.status_code == 200, response.content
        assert telegram_api.calls == []

    keys = flow.telegram_trigger_node_list.values_list(
        "webhook_trigger__path", "telegram_bot_api_key_secret__name"
    )
    assert dict(keys) == {"named-path": new_key.name, "unnamed-path": "BOT-unnamed-path"}
    registered_urls = {bot: params["url"] for bot, params in telegram_api.set_webhook_requests}
    assert registered_urls.get(NEW_BOT_KEY) == _callback_url(triggers["named-path"])
    assert "111:named-path" not in registered_urls


@pytest.mark.parametrize(
    ("old_key_state", "key_of_the_new_node"),
    [("live", "OLD_BOT"), ("placeholder", "NEW_BOT"), ("binned", "NEW_BOT")],
)
def test_replacing_a_flow_puts_a_placeholder_for_the_named_bot_key_only_where_the_old_one_is_dead(
    admin_client,
    acme,
    telegram_api,
    django_capture_on_commit_callbacks,
    old_key_state,
    key_of_the_new_node,
):
    """A working bot must not go silent because the organization lacks the key the file names."""
    old_key = linkable_secret(
        acme, "OLD_BOT", "111:old-bot", is_placeholder=old_key_state == "placeholder"
    )
    trigger = trigger_with_auth(acme, "telegram", linkable_secret(acme, "TG_AUTH"), path="tg-path")
    with django_capture_on_commit_callbacks(execute=True):
        flow = telegram_node(acme, old_key, trigger=trigger).graph
    export_data = export_flow(flow)
    TELEGRAM_NODE_SITE.entry(export_data)["telegram_bot_api_key_secret_name"] = "NEW_BOT"
    if old_key_state == "binned":
        old_key.delete()
    telegram_api.forget_calls()

    with django_capture_on_commit_callbacks(execute=True):
        response = _replace_flow(admin_client, export_data)

    # The placeholder is there to fill in, whether the node uses it or not.
    assert _created_secret(response, acme).name == "NEW_BOT"
    node = flow.telegram_trigger_node_list.get()
    assert node.telegram_bot_api_key_secret.name == key_of_the_new_node
    # The old bot keeps the webhook it has, and Telegram gets no placeholder as a bot key.
    assert {"setWebhook", "deleteWebhook"}.isdisjoint(telegram_api.calls)
    real_bots = set() if old_key_state == "placeholder" else {"111:old-bot"}
    assert set(telegram_api.bots_called) <= real_bots
