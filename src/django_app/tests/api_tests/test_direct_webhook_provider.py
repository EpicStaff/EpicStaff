"""The direct webhook provider: a trigger reached on the server's own public address.

A direct trigger has no settings of its own. Choosing the provider is all a client does;
the address comes from WEBHOOK_PUBLIC_BASE_URL, and the config row that makes the webhook
service serve the path is kept in step with `provider_type` by the backend.
"""

import copy
import itertools

import pytest
from django.conf import settings as django_settings
from django.urls import reverse
from rbac.models import Organization
from src.shared.models import WebhookConfigData

from tables.import_export.enums import EntityType
from tables.import_export.preparation import convert_to_current_version
from tables.import_export.registry import entity_registry
from tables.import_export.schemas import ImportSettings
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.import_service import ImportService
from tables.models import Graph, PythonCode, TelegramTriggerNode, WebhookTriggerNode
from tables.models.webhook_models import (
    DirectWebhookConfig,
    NgrokWebhookConfig,
    ProviderType,
    RealtimeChannel,
    TwilioChannel,
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.services.secrets import secret_service
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.error_envelope import details_by_attr
from tests.helpers import UNRESTRICTED_EXPORT_POLICY

PUBLIC_BASE_URL = "https://staff.example.com"
TRIGGERS_URL = reverse("webhooktrigger-list")
TELEGRAM_NEEDS_PUBLIC_HTTPS = (
    "Telegram needs a public https address. Set WEBHOOK_PUBLIC_BASE_URL to this server's "
    "https address, or use Ngrok."
)
TWILIO_NEEDS_PUBLIC_HTTPS = (
    "Twilio needs a public https address. Set WEBHOOK_PUBLIC_BASE_URL to this server's "
    "https address, or use Ngrok."
)
# At least 32 characters, and only those Telegram allows in a secret token.
TELEGRAM_SECRET_TOKEN = "TelegramSecretToken_abcdefghijklmnopqrstuvwxyz"
ROTATED_TELEGRAM_SECRET_TOKEN = "RotatedTelegramToken_abcdefghijklmnopqrstuvwxyz"

_secret_name_counter = itertools.count(1)
_graph_name_counter = itertools.count(1)


@pytest.fixture(autouse=True)
def public_base_url(settings):
    settings.WEBHOOK_PUBLIC_BASE_URL = PUBLIC_BASE_URL


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Importing Organization")


def _trigger_url(trigger) -> str:
    return reverse("webhooktrigger-detail", args=[trigger.id])


def _ngrok_config_payload(org) -> dict:
    secret = secret_service.create(
        text="ngrok-token", org=org, name=f"direct-provider-test-{next(_secret_name_counter)}"
    )
    return {"name": "tunnel", "auth_token_secret_id": secret.id, "domain": None}


def _ngrok_trigger(org, path: str) -> WebhookTrigger:
    trigger = WebhookTrigger.objects.create(path=path, provider_type=ProviderType.NGROK, org=org)
    NgrokWebhookConfig.objects.create(trigger=trigger, name="tunnel", domain="my.ngrok.app")
    return trigger


def _direct_trigger(org, path: str) -> WebhookTrigger:
    trigger = WebhookTrigger.objects.create(path=path, provider_type=ProviderType.DIRECT, org=org)
    DirectWebhookConfig.objects.create(trigger=trigger)
    return trigger


def _make_secret(org, text: str):
    return secret_service.create(
        text=text, org=org, name=f"direct-provider-test-{next(_secret_name_counter)}"
    )


def _telegram_node(org, trigger) -> TelegramTriggerNode:
    graph = Graph.objects.create(name=f"telegram-graph-{next(_graph_name_counter)}", org=org)
    return TelegramTriggerNode.objects.create(
        node_name="telegram", graph=graph, webhook_trigger=trigger
    )


def _registered_telegram_node_ids(register_telegram_trigger_mock) -> list[int]:
    return [
        call.kwargs["telegram_trigger_instance"].pk
        for call in register_telegram_trigger_mock.call_args_list
    ]


def _tunnel_config_messages(redis_client_mock) -> list[str]:
    """The config sets sent to the webhook service, oldest first."""
    return [
        call.kwargs["message"]
        for call in redis_client_mock.publish.call_args_list
        if call.kwargs.get("channel") == django_settings.REDIS_TUNNEL_CONFIG_CHANNEL
    ]


def _registered_tunnel_ids(redis_client_mock) -> set[str]:
    """The ids of the tunnels in the last config set sent to the webhook service."""
    config_messages = _tunnel_config_messages(redis_client_mock)
    assert config_messages, "the webhook service was sent no config set"
    config_set = WebhookConfigData.model_validate_json(config_messages[-1])
    return {
        config.unique_id for config in [*config_set.ngrok_configs, *config_set.direct_configs]
    }


def _config_models_of(trigger) -> set:
    return {
        config_model
        for config_model in (NgrokWebhookConfig, DirectWebhookConfig)
        if config_model.objects.filter(trigger=trigger).exists()
    }


@pytest.mark.django_db
class TestDirectTriggerApi:
    def test_choosing_the_provider_is_enough_to_get_a_served_trigger_and_its_url(self, auth_client):
        response = auth_client.post(
            TRIGGERS_URL, {"path": "orders", "provider_type": "direct"}, format="json"
        )

        assert response.status_code == 201, response.json()
        body = response.json()
        assert body["provider_type"] == "direct"
        trigger = WebhookTrigger.objects.get(pk=body["id"])
        assert body["live_url"] == f"{PUBLIC_BASE_URL}/webhooks/{trigger.public_id.hex}/orders"
        # A new trigger never answers on the old one-segment URL.
        assert body["legacy_url"] is None
        assert body["ngrok_config"] is None
        assert "localhost_config" not in body and "direct_config" not in body
        assert _config_models_of(trigger) == {DirectWebhookConfig}

    def test_the_old_provider_name_is_refused(self, auth_client):
        response = auth_client.post(
            TRIGGERS_URL, {"path": "orders", "provider_type": "localhost"}, format="json"
        )

        assert response.status_code == 400, response.json()
        assert not WebhookTrigger.objects.filter(path="orders").exists()

    def test_ngrok_settings_are_refused_on_a_new_direct_trigger(self, auth_client, default_org):
        response = auth_client.post(
            TRIGGERS_URL,
            {
                "path": "orders",
                "provider_type": "direct",
                "ngrok_config": _ngrok_config_payload(default_org),
            },
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert details_by_attr(response.json()) == {
            None: ["ngrok_config is not allowed when provider_type is 'direct'."]
        }
        assert not WebhookTrigger.objects.filter(path="orders").exists()

    def test_ngrok_settings_alone_are_refused_on_an_existing_direct_trigger(
        self, auth_client, default_org
    ):
        """The request names no provider, so the provider the trigger already has decides."""
        trigger = WebhookTrigger.objects.create(
            path="orders", provider_type=ProviderType.DIRECT, org=default_org
        )
        DirectWebhookConfig.objects.create(trigger=trigger)

        response = auth_client.patch(
            _trigger_url(trigger),
            {"ngrok_config": _ngrok_config_payload(default_org)},
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert _config_models_of(trigger) == {DirectWebhookConfig}

    def test_an_ngrok_trigger_can_be_renamed_without_resending_its_settings(
        self, auth_client, default_org
    ):
        trigger = WebhookTrigger.objects.create(
            path="orders", provider_type=ProviderType.NGROK, org=default_org
        )
        NgrokWebhookConfig.objects.create(trigger=trigger, name="tunnel", domain="my.ngrok.app")

        response = auth_client.patch(_trigger_url(trigger), {"path": "invoices"}, format="json")

        assert response.status_code == 200, response.json()
        assert response.json()["path"] == "invoices"
        assert NgrokWebhookConfig.objects.get(trigger=trigger).domain == "my.ngrok.app"

    def test_switching_from_ngrok_to_direct_closes_the_tunnel_and_answers_as_direct(
        self, auth_client, default_org
    ):
        trigger = WebhookTrigger.objects.create(
            path="orders", provider_type=ProviderType.NGROK, org=default_org
        )
        NgrokWebhookConfig.objects.create(trigger=trigger, name="tunnel", domain="my.ngrok.app")

        response = auth_client.patch(
            _trigger_url(trigger), {"provider_type": "direct"}, format="json"
        )

        assert response.status_code == 200, response.json()
        assert _config_models_of(trigger) == {DirectWebhookConfig}
        body = response.json()
        assert body["provider_type"] == "direct"
        # The response describes the trigger as it now is, not the tunnel it just dropped.
        assert body["ngrok_config"] is None
        assert body["live_url"] == f"{PUBLIC_BASE_URL}/webhooks/{trigger.public_id.hex}/orders"


@pytest.mark.django_db
class TestRenamedTriggerReachesTheWebhookService:
    """A rename saves no config row, so no config signal tells the webhook service; without
    its own push the service would serve the old path until the next full sync."""

    @pytest.mark.parametrize(
        ("make_trigger", "provider"),
        [(_direct_trigger, "direct"), (_ngrok_trigger, "ngrok")],
        ids=["direct", "ngrok-without-resending-its-settings"],
    )
    def test_the_new_path_is_registered_and_the_old_one_dropped(
        self,
        auth_client,
        default_org,
        redis_client_mock,
        django_capture_on_commit_callbacks,
        make_trigger,
        provider,
    ):
        trigger = make_trigger(default_org, "orders")

        with django_capture_on_commit_callbacks(execute=True):
            response = auth_client.patch(
                _trigger_url(trigger), {"path": "invoices"}, format="json"
            )

        assert response.status_code == 200, response.json()
        registered = _registered_tunnel_ids(redis_client_mock)
        assert f"{provider}:{default_org.id}:invoices" in registered
        assert f"{provider}:{default_org.id}:orders" not in registered


@pytest.mark.django_db
class TestRenamedTriggerReachesTelegram:
    """Telegram keeps calling the URL it was given, with the old path, which the webhook
    service stops serving at once: a rename registers the trigger's Telegram nodes again."""

    def test_a_telegram_node_on_the_trigger_is_registered_again(
        self, auth_client, default_org, redis_client_mock, mock_telegram_service
    ):
        trigger = _direct_trigger(default_org, "orders")
        node = _telegram_node(default_org, trigger)
        mock_telegram_service.reset_mock()

        response = auth_client.patch(_trigger_url(trigger), {"path": "invoices"}, format="json")

        assert response.status_code == 200, response.json()
        assert "telegram_registration_warning" not in response.json()
        assert _registered_telegram_node_ids(mock_telegram_service) == [node.pk]

    def test_a_trigger_without_telegram_nodes_registers_nothing(
        self, auth_client, default_org, mock_telegram_service
    ):
        trigger = _direct_trigger(default_org, "orders")

        response = auth_client.patch(_trigger_url(trigger), {"path": "invoices"}, format="json")

        assert response.status_code == 200, response.json()
        assert mock_telegram_service.call_count == 0

    def test_saving_the_trigger_without_a_new_path_registers_nothing(
        self, auth_client, default_org, redis_client_mock, mock_telegram_service
    ):
        trigger = _direct_trigger(default_org, "orders")
        _telegram_node(default_org, trigger)
        mock_telegram_service.reset_mock()

        response = auth_client.patch(_trigger_url(trigger), {"path": "orders"}, format="json")

        assert response.status_code == 200, response.json()
        assert mock_telegram_service.call_count == 0

    def test_a_rename_with_a_new_telegram_secret_registers_each_node_once(
        self, auth_client, default_org, redis_client_mock, mock_telegram_service
    ):
        trigger = _direct_trigger(default_org, "orders")
        WebhookTriggerAuth.objects.create(
            trigger=trigger,
            kind=WebhookTriggerAuthKind.TELEGRAM,
            secret=_make_secret(default_org, TELEGRAM_SECRET_TOKEN),
        )
        node = _telegram_node(default_org, trigger)
        rotated_secret = _make_secret(default_org, ROTATED_TELEGRAM_SECRET_TOKEN)
        mock_telegram_service.reset_mock()

        response = auth_client.patch(
            _trigger_url(trigger),
            {"path": "invoices", "auth_secret_id": rotated_secret.id},
            format="json",
        )

        assert response.status_code == 200, response.json()
        assert WebhookTriggerAuth.objects.get(trigger=trigger).secret_id == rotated_secret.id
        assert _registered_telegram_node_ids(mock_telegram_service) == [node.pk]

    def test_a_failed_registration_keeps_the_rename_and_is_reported_as_a_warning(
        self, auth_client, default_org, redis_client_mock, mock_telegram_service
    ):
        trigger = _direct_trigger(default_org, "orders")
        node = _telegram_node(default_org, trigger)
        mock_telegram_service.side_effect = RuntimeError("Telegram is unreachable")

        response = auth_client.patch(_trigger_url(trigger), {"path": "invoices"}, format="json")

        assert response.status_code == 200, response.json()
        assert response.json()["path"] == "invoices"
        assert response.json()["telegram_registration_warning"] == (
            "The new path was saved, but re-registering it with Telegram failed for one or "
            f"more nodes and will need to be retried: node {node.pk}: RuntimeError"
        )
        trigger.refresh_from_db()
        assert trigger.path == "invoices"


@pytest.mark.django_db
class TestTelegramOrTwilioAuthOnADirectTriggerWithoutPublicHttps:
    """update() saves the path and provider before the auth, outside a transaction, so an
    auth the server cannot serve is refused before anything is saved or sent."""

    @pytest.mark.parametrize(
        ("auth_kind", "sends_secret", "expected_details"),
        [
            ("telegram", True, {"auth_kind": [TELEGRAM_NEEDS_PUBLIC_HTTPS]}),
            ("twilio", False, {"auth_kind": [TWILIO_NEEDS_PUBLIC_HTTPS]}),
        ],
        ids=["telegram", "twilio"],
    )
    def test_a_rename_with_the_auth_is_refused_and_nothing_is_saved_or_sent(
        self,
        auth_client,
        default_org,
        redis_client_mock,
        django_capture_on_commit_callbacks,
        server_without_public_https,
        auth_kind,
        sends_secret,
        expected_details,
    ):
        trigger = _direct_trigger(default_org, "orders")
        payload = {"path": "invoices", "auth_kind": auth_kind}
        if sends_secret:
            payload["auth_secret_id"] = _make_secret(default_org, TELEGRAM_SECRET_TOKEN).id

        with django_capture_on_commit_callbacks(execute=True):
            response = auth_client.patch(_trigger_url(trigger), payload, format="json")

        assert response.status_code == 400, response.json()
        assert details_by_attr(response.json()) == expected_details
        trigger.refresh_from_db()
        assert trigger.path == "orders"
        assert not WebhookTriggerAuth.all_objects.filter(trigger=trigger).exists()
        assert _tunnel_config_messages(redis_client_mock) == []

    def test_a_switch_to_direct_with_a_new_telegram_auth_is_refused_on_the_provider(
        self, auth_client, default_org, server_without_public_https
    ):
        trigger = _ngrok_trigger(default_org, "orders")

        response = auth_client.patch(
            _trigger_url(trigger),
            {
                "provider_type": "direct",
                "auth_kind": "telegram",
                "auth_secret_id": _make_secret(default_org, TELEGRAM_SECRET_TOKEN).id,
            },
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert details_by_attr(response.json()) == {"provider_type": [TELEGRAM_NEEDS_PUBLIC_HTTPS]}
        trigger.refresh_from_db()
        assert trigger.provider_type == ProviderType.NGROK

    def test_a_new_telegram_secret_alone_is_refused_on_the_secret_field(
        self, auth_client, default_org, server_without_public_https
    ):
        """The kind is the stored one, so the error goes on the field the request sent."""
        trigger = _direct_trigger(default_org, "orders")
        current_secret = _make_secret(default_org, TELEGRAM_SECRET_TOKEN)
        WebhookTriggerAuth.objects.create(
            trigger=trigger, kind=WebhookTriggerAuthKind.TELEGRAM, secret=current_secret
        )
        rotated_secret = _make_secret(default_org, ROTATED_TELEGRAM_SECRET_TOKEN)

        response = auth_client.patch(
            _trigger_url(trigger),
            {"path": "invoices", "auth_secret_id": rotated_secret.id},
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert details_by_attr(response.json()) == {"auth_secret_id": [TELEGRAM_NEEDS_PUBLIC_HTTPS]}
        trigger.refresh_from_db()
        assert trigger.path == "orders"
        assert WebhookTriggerAuth.objects.get(trigger=trigger).secret_id == current_secret.id

    def test_a_rename_that_sends_back_the_current_telegram_auth_is_accepted(
        self, auth_client, default_org, server_without_public_https
    ):
        """An edit form resends the auth it shows; an unchanged auth sets nothing."""
        trigger = _direct_trigger(default_org, "orders")
        current_secret = _make_secret(default_org, TELEGRAM_SECRET_TOKEN)
        WebhookTriggerAuth.objects.create(
            trigger=trigger, kind=WebhookTriggerAuthKind.TELEGRAM, secret=current_secret
        )

        response = auth_client.patch(
            _trigger_url(trigger),
            {"path": "invoices", "auth_kind": "telegram", "auth_secret_id": current_secret.id},
            format="json",
        )

        assert response.status_code == 200, response.json()
        trigger.refresh_from_db()
        assert trigger.path == "invoices"

    def test_a_new_direct_trigger_with_telegram_auth_is_refused_on_the_auth_kind(
        self, auth_client, default_org, server_without_public_https
    ):
        response = auth_client.post(
            TRIGGERS_URL,
            {
                "path": "orders",
                "provider_type": "direct",
                "auth_kind": "telegram",
                "auth_secret_id": _make_secret(default_org, TELEGRAM_SECRET_TOKEN).id,
            },
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert details_by_attr(response.json()) == {"auth_kind": [TELEGRAM_NEEDS_PUBLIC_HTTPS]}
        assert not WebhookTrigger.all_objects.filter(path="orders").exists()


@pytest.mark.django_db
class TestSwitchingToDirectWithoutPublicHttps:
    """Telegram and Twilio only call a public https address. A trigger they already use
    keeps its provider rather than become direct on a server without one."""

    def test_a_trigger_with_telegram_auth_is_refused(
        self, auth_client, default_org, server_without_public_https
    ):
        trigger = _ngrok_trigger(default_org, "orders")
        WebhookTriggerAuth.objects.create(trigger=trigger, kind=WebhookTriggerAuthKind.TELEGRAM)

        response = auth_client.patch(
            _trigger_url(trigger), {"provider_type": "direct"}, format="json"
        )

        assert response.status_code == 400, response.json()
        assert details_by_attr(response.json()) == {"provider_type": [TELEGRAM_NEEDS_PUBLIC_HTTPS]}
        trigger.refresh_from_db()
        assert trigger.provider_type == ProviderType.NGROK
        assert _config_models_of(trigger) == {NgrokWebhookConfig}

    def test_asking_for_another_auth_kind_in_the_same_request_leaves_the_trigger_unchanged(
        self, auth_client, default_org, server_without_public_https
    ):
        """The auth kind cannot change, so the request is refused before anything is saved
        rather than after the provider switch."""
        trigger = _ngrok_trigger(default_org, "orders")
        WebhookTriggerAuth.objects.create(trigger=trigger, kind=WebhookTriggerAuthKind.TELEGRAM)

        response = auth_client.patch(
            _trigger_url(trigger),
            {"provider_type": "direct", "auth_kind": "webhook"},
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert details_by_attr(response.json()) == {"provider_type": [TELEGRAM_NEEDS_PUBLIC_HTTPS]}
        trigger.refresh_from_db()
        assert trigger.provider_type == ProviderType.NGROK
        assert _config_models_of(trigger) == {NgrokWebhookConfig}

    def test_a_trigger_with_a_telegram_node_is_refused(
        self,
        auth_client,
        default_org,
        mock_telegram_service,
        redis_client_mock,
        server_without_public_https,
    ):
        trigger = _ngrok_trigger(default_org, "orders")
        TelegramTriggerNode.objects.create(
            node_name="telegram",
            graph=Graph.objects.create(name="telegram-graph", org=default_org),
            webhook_trigger=trigger,
        )

        response = auth_client.patch(
            _trigger_url(trigger), {"provider_type": "direct"}, format="json"
        )

        assert response.status_code == 400, response.json()
        assert details_by_attr(response.json()) == {"provider_type": [TELEGRAM_NEEDS_PUBLIC_HTTPS]}
        trigger.refresh_from_db()
        assert trigger.provider_type == ProviderType.NGROK

    def test_a_trigger_reserved_for_twilio_is_refused(
        self, auth_client, default_org, server_without_public_https
    ):
        trigger = _ngrok_trigger(default_org, "orders")
        WebhookTriggerAuth.objects.create(trigger=trigger, kind=WebhookTriggerAuthKind.TWILIO)

        response = auth_client.patch(
            _trigger_url(trigger), {"provider_type": "direct"}, format="json"
        )

        assert response.status_code == 400, response.json()
        assert details_by_attr(response.json()) == {"provider_type": [TWILIO_NEEDS_PUBLIC_HTTPS]}
        trigger.refresh_from_db()
        assert trigger.provider_type == ProviderType.NGROK

    def test_a_trigger_whose_only_telegram_node_is_in_the_recycle_bin_is_refused(
        self,
        auth_client,
        default_org,
        mock_telegram_service,
        redis_client_mock,
        server_without_public_https,
    ):
        """A binned node keeps its trigger and is back on it when its flow is restored."""
        trigger = _ngrok_trigger(default_org, "orders")
        node = _telegram_node(default_org, trigger)
        node.graph.delete()
        assert not TelegramTriggerNode.objects.filter(pk=node.pk).exists()
        # Registration is mocked, so no telegram auth was stored: only the node can refuse.
        assert not WebhookTriggerAuth.all_objects.filter(trigger=trigger).exists()

        response = auth_client.patch(
            _trigger_url(trigger), {"provider_type": "direct"}, format="json"
        )

        assert response.status_code == 400, response.json()
        assert details_by_attr(response.json()) == {"provider_type": [TELEGRAM_NEEDS_PUBLIC_HTTPS]}
        trigger.refresh_from_db()
        assert trigger.provider_type == ProviderType.NGROK

    def test_a_trigger_whose_only_twilio_channel_is_in_the_recycle_bin_is_refused(
        self, auth_client, default_org, server_without_public_https
    ):
        """A binned channel keeps its trigger and is back on it when it is restored."""
        trigger = _ngrok_trigger(default_org, "orders")
        realtime_channel = RealtimeChannel.objects.create(name="voice", org=default_org)
        TwilioChannel.objects.create(
            channel=realtime_channel,
            account_sid="AC_test",
            auth_token_secret=_make_secret(default_org, "twilio-auth-token"),
            webhook_trigger=trigger,
        )
        realtime_channel.delete()
        assert TwilioChannel.deleted_objects.filter(
            channel=realtime_channel, webhook_trigger=trigger
        ).exists()
        # The twilio auth the channel stored would refuse the switch on its own; without it
        # only the binned channel can.
        WebhookTriggerAuth.all_objects.filter(trigger=trigger).delete()

        response = auth_client.patch(
            _trigger_url(trigger), {"provider_type": "direct"}, format="json"
        )

        assert response.status_code == 400, response.json()
        assert details_by_attr(response.json()) == {"provider_type": [TWILIO_NEEDS_PUBLIC_HTTPS]}
        trigger.refresh_from_db()
        assert trigger.provider_type == ProviderType.NGROK

    def test_a_trigger_with_telegram_auth_switches_on_a_server_with_public_https(
        self, auth_client, default_org, server_with_public_https
    ):
        trigger = _ngrok_trigger(default_org, "orders")
        WebhookTriggerAuth.objects.create(trigger=trigger, kind=WebhookTriggerAuthKind.TELEGRAM)

        response = auth_client.patch(
            _trigger_url(trigger), {"provider_type": "direct"}, format="json"
        )

        assert response.status_code == 200, response.json()
        assert (
            response.json()["live_url"]
            == f"{PUBLIC_BASE_URL}/webhooks/{trigger.public_id.hex}/orders"
        )
        assert _config_models_of(trigger) == {DirectWebhookConfig}

    def test_a_trigger_that_is_already_direct_can_still_be_renamed(
        self, auth_client, default_org, server_without_public_https
    ):
        """Only the switch is refused: a direct trigger set up while the server had a
        public https address stays editable."""
        trigger = _direct_trigger(default_org, "orders")
        WebhookTriggerAuth.objects.create(trigger=trigger, kind=WebhookTriggerAuthKind.TELEGRAM)

        response = auth_client.patch(_trigger_url(trigger), {"path": "invoices"}, format="json")

        assert response.status_code == 200, response.json()
        trigger.refresh_from_db()
        assert trigger.path == "invoices"


@pytest.mark.django_db
class TestSyncProviderConfig:
    """The trigger has exactly one config row, of its provider; none without a provider."""

    @pytest.mark.parametrize(
        ("provider_type", "expected"),
        [
            (ProviderType.DIRECT, {DirectWebhookConfig}),
            (ProviderType.NGROK, {NgrokWebhookConfig}),
            (None, set()),
        ],
        ids=["direct", "ngrok", "no-provider"],
    )
    def test_rows_of_other_providers_are_removed(self, default_org, provider_type, expected):
        trigger = WebhookTrigger.objects.create(
            path="orders", provider_type=provider_type, org=default_org
        )
        # Rows of both providers, as a provider switch that went wrong would leave.
        NgrokWebhookConfig.objects.create(trigger=trigger, name="tunnel")
        DirectWebhookConfig.objects.create(trigger=trigger)

        WebhookTriggerService().sync_provider_config(trigger)

        assert _config_models_of(trigger) == expected

    def test_a_direct_trigger_gets_its_row_once_however_often_it_is_synced(self, default_org):
        trigger = WebhookTrigger.objects.create(
            path="orders", provider_type=ProviderType.DIRECT, org=default_org
        )

        WebhookTriggerService().sync_provider_config(trigger)
        WebhookTriggerService().sync_provider_config(trigger)

        assert DirectWebhookConfig.objects.filter(trigger=trigger).count() == 1

    def test_an_ngrok_trigger_without_settings_keeps_the_settings_it_has(self, default_org):
        trigger = WebhookTrigger.objects.create(
            path="orders", provider_type=ProviderType.NGROK, org=default_org
        )
        NgrokWebhookConfig.objects.create(trigger=trigger, name="tunnel", domain="my.ngrok.app")

        WebhookTriggerService().sync_provider_config(trigger, ngrok_data={})

        assert NgrokWebhookConfig.objects.get(trigger=trigger).domain == "my.ngrok.app"

    def test_an_ngrok_trigger_takes_the_settings_it_is_given(self, default_org):
        trigger = WebhookTrigger.objects.create(
            path="orders", provider_type=ProviderType.NGROK, org=default_org
        )
        NgrokWebhookConfig.objects.create(trigger=trigger, name="tunnel", domain="old.ngrok.app")

        WebhookTriggerService().sync_provider_config(
            trigger, ngrok_data={"name": "tunnel", "domain": "new.ngrok.app"}
        )

        assert NgrokWebhookConfig.objects.get(trigger=trigger).domain == "new.ngrok.app"


@pytest.mark.django_db
class TestDirectTriggerUrl:
    def test_the_address_is_the_setting_and_needs_no_running_webhook_service(self, default_org):
        """Nothing is read from Redis: the webhook service publishes no URL for it."""
        trigger = WebhookTrigger.objects.create(
            path="orders", provider_type=ProviderType.DIRECT, org=default_org
        )
        DirectWebhookConfig.objects.create(trigger=trigger)
        service = WebhookTriggerService()

        assert service.get_tunnel_url_for_trigger(trigger) == PUBLIC_BASE_URL
        assert service.wait_for_tunnel_url_for_trigger(trigger, timeout=0.5) == PUBLIC_BASE_URL

    def test_a_direct_trigger_in_the_recycle_bin_has_no_address(self, default_org):
        trigger = WebhookTrigger.objects.create(
            path="orders", provider_type=ProviderType.DIRECT, org=default_org
        )
        DirectWebhookConfig.objects.create(trigger=trigger)
        trigger.delete()
        binned = WebhookTrigger.all_objects.get(pk=trigger.pk)

        assert WebhookTriggerService().get_tunnel_url_for_trigger(binned) is None

    def test_it_is_registered_with_the_webhook_service_under_the_id_django_filters_by(
        self, default_org
    ):
        """The webhook service echoes this id on every request; Django must recognise it."""
        trigger = WebhookTrigger.objects.create(
            path="orders", provider_type=ProviderType.DIRECT, org=default_org
        )
        config = DirectWebhookConfig.objects.create(trigger=trigger)
        service = WebhookTriggerService()

        wire_config = service.converter_service.convert_direct_webhook_config_to_pydantic(config)

        assert wire_config.unique_id == config.get_redis_key() == f"direct:{default_org.id}:orders"
        assert service.get_trigger_filters(path="orders", config_id=wire_config.unique_id) == {
            "webhook_trigger__path": "orders",
            "webhook_trigger__active": True,
            "webhook_trigger__is_enabled": True,
            "webhook_trigger__provider_type": "direct",
            "webhook_trigger__org_id": default_org.id,
        }


def _export_graph_with_direct_trigger(org) -> dict:
    graph = Graph.objects.create(name="direct-source-graph", org=org)
    trigger = WebhookTrigger.objects.create(
        path="orders", provider_type=ProviderType.DIRECT, org=org
    )
    DirectWebhookConfig.objects.create(trigger=trigger)
    code = PythonCode.objects.create(code="def main(): ...", entrypoint="main")
    WebhookTriggerNode.objects.create(
        graph=graph, node_name="hook", webhook_trigger=trigger, python_code=code
    )
    return (
        ExportService(entity_registry)
        .export_entities(EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY)
        .data
    )


def _import_graph(export_data, org) -> WebhookTrigger:
    id_mapper, _ = ImportService(entity_registry).import_data(
        copy.deepcopy(export_data), EntityType.GRAPH, settings=ImportSettings(), org_id=org.id
    )
    graph_id = id_mapper.get_created_ids(EntityType.GRAPH)[0]
    return WebhookTriggerNode.objects.get(graph_id=graph_id).webhook_trigger


@pytest.mark.django_db
class TestDirectTriggerImport:
    """An imported direct trigger works at once: there is nothing left to configure, and
    no API field through which a client could add the config row afterwards."""

    def test_an_imported_direct_trigger_is_served_in_the_importing_organization(
        self, default_org, other_org
    ):
        export_data = _export_graph_with_direct_trigger(default_org)

        imported = _import_graph(export_data, other_org)

        assert imported.org_id == other_org.id
        assert imported.provider_type == ProviderType.DIRECT
        assert _config_models_of(imported) == {DirectWebhookConfig}
        assert WebhookTriggerService().get_tunnel_url_for_trigger(imported) == PUBLIC_BASE_URL

    def test_a_file_exported_while_the_provider_was_called_localhost_imports_as_direct(
        self, default_org, other_org
    ):
        export_data = _export_graph_with_direct_trigger(default_org)
        export_data["version"] = 6
        for trigger in export_data[EntityType.WEBHOOK_TRIGGER]:
            trigger["provider_type"] = "localhost"

        imported = _import_graph(convert_to_current_version(export_data), other_org)

        assert imported.provider_type == ProviderType.DIRECT
        assert _config_models_of(imported) == {DirectWebhookConfig}
