"""The direct webhook provider: a trigger reached on the server's own public address.

A direct trigger has no settings of its own. Choosing the provider is all a client does;
the address comes from WEBHOOK_PUBLIC_BASE_URL, and the config row that makes the webhook
service serve the path is kept in step with `provider_type` by the backend.
"""

import copy
import itertools

import pytest
from django.urls import reverse
from rbac.models import Organization

from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.schemas import ImportSettings
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.import_service import ImportService
from tables.models import Graph, PythonCode, WebhookTriggerNode
from tables.models.webhook_models import (
    DirectWebhookConfig,
    NgrokWebhookConfig,
    ProviderType,
    WebhookTrigger,
)
from tables.services.secrets import secret_service
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.helpers import UNRESTRICTED_EXPORT_POLICY

PUBLIC_BASE_URL = "https://staff.example.com"
TRIGGERS_URL = reverse("webhooktrigger-list")

_secret_name_counter = itertools.count(1)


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
        assert body["live_url"] == f"{PUBLIC_BASE_URL}/webhooks/orders"
        assert body["ngrok_config"] is None
        assert "localhost_config" not in body and "direct_config" not in body
        trigger = WebhookTrigger.objects.get(pk=body["id"])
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
        assert "ngrok_config" in response.json()["message"]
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
        assert body["live_url"] == f"{PUBLIC_BASE_URL}/webhooks/orders"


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

        imported = _import_graph(export_data, other_org)

        assert imported.provider_type == ProviderType.DIRECT
        assert _config_models_of(imported) == {DirectWebhookConfig}
