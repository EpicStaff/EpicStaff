"""A webhook trigger is reached on the server's own public address.

A trigger has no provider and no settings of its own: the address comes from
WEBHOOK_PUBLIC_BASE_URL, and every live, online trigger is in the config set Django
publishes to the webhook service. A saved, binned, restored, purged or imported trigger
publishes that set again once its transaction commits.
"""

import copy
import itertools
import json

import pytest
from django.db import transaction
from django.urls import reverse
from rbac.models import Organization
from rest_framework import status
from src.shared.models import TRIGGER_CONFIG_CHANNEL, WebhookConfigData

from tables.import_export.enums import EntityType
from tables.import_export.preparation import convert_to_current_version
from tables.import_export.registry import entity_registry
from tables.import_export.schemas import ImportSettings
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.import_service import ImportService
from tables.models import Graph, PythonCode, TelegramTriggerNode, WebhookTriggerNode
from tables.models.webhook_models import (
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.services.recycle_bin.restore_service import RestoreService
from tables.services.secrets import secret_service
from tables.services.webhook_reachability import (
    TELEGRAM_NEEDS_PUBLIC_HTTPS,
    TWILIO_NEEDS_PUBLIC_HTTPS,
)
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

PUBLIC_BASE_URL = "https://staff.example.com"
TRIGGERS_URL = reverse("webhooktrigger-list")
# At least 32 characters, and only those Telegram allows in a secret token.
TELEGRAM_SECRET_TOKEN = "TelegramSecretToken_abcdefghijklmnopqrstuvwxyz"
ROTATED_TELEGRAM_SECRET_TOKEN = "RotatedTelegramToken_abcdefghijklmnopqrstuvwxyz"
# What a client built for the provider-era API still sends; the API ignores both.
PROVIDER_ERA_FIELDS = {
    "provider_type": "ngrok",
    "ngrok_config": {"name": "old-config", "auth_token_secret_id": 1, "domain": "my.ngrok.app"},
}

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


def _live_url(trigger) -> str:
    return f"{PUBLIC_BASE_URL}/webhooks/{trigger.public_id.hex}/{trigger.path}"


def _trigger(org, path: str, **fields) -> WebhookTrigger:
    return WebhookTrigger.objects.create(path=path, org=org, **fields)


def _make_secret(org, text: str):
    return secret_service.create(
        text=text, org=org, name=f"server-address-test-{next(_secret_name_counter)}"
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


def _config_messages(redis_client_mock) -> list[str]:
    """The config sets sent to the webhook service, oldest first."""
    return [
        call.kwargs["message"]
        for call in redis_client_mock.publish.call_args_list
        if call.kwargs.get("channel") == TRIGGER_CONFIG_CHANNEL
    ]


def _published_config_ids(redis_client_mock) -> set[str]:
    """The ids of the configs in the last config set sent to the webhook service."""
    config_messages = _config_messages(redis_client_mock)
    assert config_messages, "the webhook service was sent no config set"
    config_set = WebhookConfigData.model_validate_json(config_messages[-1])
    return {config.config_id for config in config_set.triggers}


@pytest.mark.django_db
class TestCreatingATrigger:
    def test_a_path_is_enough_to_get_a_served_trigger_and_its_url(
        self, auth_client, default_org, redis_client_mock, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = auth_client.post(TRIGGERS_URL, {"path": "orders"}, format="json")

        assert response.status_code == 201, response.json()
        body = response.json()
        trigger = WebhookTrigger.objects.get(pk=body["id"])
        assert body["live_url"] == _live_url(trigger)
        # A new trigger never answers on the old one-segment URL.
        assert body["legacy_url"] is None
        assert _published_config_ids(redis_client_mock) == {f"{default_org.id}:orders"}

    def test_a_new_telegram_auth_is_refused_on_the_auth_kind_without_public_https(
        self, auth_client, default_org, server_without_public_https
    ):
        response = auth_client.post(
            TRIGGERS_URL,
            {
                "path": "orders",
                "auth_kind": "telegram",
                "auth_secret_id": _make_secret(default_org, TELEGRAM_SECRET_TOKEN).id,
            },
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert response.json()["message"] == f"auth_kind: {TELEGRAM_NEEDS_PUBLIC_HTTPS}"
        assert not WebhookTrigger.all_objects.filter(path="orders").exists()

    def test_a_new_twilio_auth_is_refused_on_the_auth_kind_without_public_https(
        self, auth_client, server_without_public_https
    ):
        response = auth_client.post(
            TRIGGERS_URL, {"path": "orders", "auth_kind": "twilio"}, format="json"
        )

        assert response.status_code == 400, response.json()
        assert response.json()["message"] == f"auth_kind: {TWILIO_NEEDS_PUBLIC_HTTPS}"
        assert not WebhookTrigger.all_objects.filter(path="orders").exists()


@pytest.mark.django_db
class TestProviderEraFieldsAreIgnored:
    """A client built for the API that had providers still sends `provider_type` and
    `ngrok_config`. Both are ignored, not refused, and neither is returned."""

    def test_on_create(self, auth_client):
        response = auth_client.post(
            TRIGGERS_URL, {"path": "orders", **PROVIDER_ERA_FIELDS}, format="json"
        )

        assert response.status_code == 201, response.json()
        body = response.json()
        assert body["live_url"] == _live_url(WebhookTrigger.objects.get(pk=body["id"]))
        assert set(PROVIDER_ERA_FIELDS).isdisjoint(body)

    @pytest.mark.parametrize("method", ["put", "patch"])
    def test_on_update(self, auth_client, default_org, method):
        trigger = _trigger(default_org, "orders")

        response = getattr(auth_client, method)(
            _trigger_url(trigger), {"path": "invoices", **PROVIDER_ERA_FIELDS}, format="json"
        )

        assert response.status_code == 200, response.json()
        body = response.json()
        trigger.refresh_from_db()
        assert (body["path"], trigger.path) == ("invoices", "invoices")
        assert body["live_url"] == _live_url(trigger)
        assert set(PROVIDER_ERA_FIELDS).isdisjoint(body)

    def test_on_read(self, auth_client, default_org):
        trigger = _trigger(default_org, "orders")

        detail = auth_client.get(_trigger_url(trigger)).json()
        listed = auth_client.get(TRIGGERS_URL).json()

        assert set(PROVIDER_ERA_FIELDS).isdisjoint(detail)
        rows = listed["results"] if isinstance(listed, dict) else listed
        assert all(set(PROVIDER_ERA_FIELDS).isdisjoint(row) for row in rows)


@pytest.mark.django_db
class TestAnotherOrganizationsTrigger:
    """Org scoping: a trigger of another organization does not exist for the caller."""

    @pytest.mark.parametrize(
        ("method", "payload"),
        [("get", None), ("put", {"path": "taken-over"}), ("delete", None)],
        ids=["get", "put", "delete"],
    )
    def test_is_404_and_left_untouched(
        self, client_as, admin_acme, acme, beta, redis_client_mock, method, payload
    ):
        trigger = _trigger(beta, "orders")
        client = client_as(admin_acme)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

        response = getattr(client, method)(
            _trigger_url(trigger), *([payload] if payload else []), format="json"
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
        trigger.refresh_from_db()
        assert (trigger.path, trigger.active) == ("orders", True)


@pytest.mark.django_db
class TestEveryLiveOnlineTriggerIsPublished:
    def test_a_trigger_saved_without_any_provider_is_sent_to_the_webhook_service(
        self, default_org, redis_client_mock
    ):
        live = _trigger(default_org, "orders")
        _trigger(default_org, "paused", is_enabled=False)
        binned = _trigger(default_org, "gone")
        binned.delete()

        assert WebhookTriggerService().register_webhooks() is True

        config_message = _config_messages(redis_client_mock)[-1]
        assert _published_config_ids(redis_client_mock) == {live.get_config_id()}
        assert "ngrok_configs" not in json.loads(config_message)

    def test_the_config_set_is_published_in_the_shape_the_webhook_service_reads(
        self, default_org, redis_client_mock
    ):
        """The channel and the keys are the wire contract: a webhook service still on the
        old shape must hear nothing rather than read an empty set."""
        trigger = _trigger(default_org, "orders")

        WebhookTriggerService().register_webhooks()

        published = redis_client_mock.publish.call_args_list[-1].kwargs
        assert published["channel"] == "webhook_trigger_configs"
        message = json.loads(published["message"])
        assert set(message) == {"triggers"}
        [wire_trigger] = message["triggers"]
        assert (wire_trigger["path"], wire_trigger["org_id"], wire_trigger["public_id"]) == (
            "orders",
            default_org.id,
            trigger.public_id.hex,
        )
        assert "name" not in wire_trigger


def _bin(trigger):
    trigger.delete()


def _restore(trigger):
    trigger.delete()
    RestoreService.restore(WebhookTrigger.all_objects.get(pk=trigger.pk))


def _purge(trigger):
    """Purges a trigger that is already in the recycle bin."""
    WebhookTrigger.all_objects.get(pk=trigger.pk).purge()


def _in_recycle_bin_if_purging(trigger, change) -> None:
    """Bins the trigger before the capture, so a purge is the only change inside it."""
    if change is _purge:
        _bin(trigger)


def _rename(trigger):
    trigger.path = "invoices"
    trigger.save()


def _switch_offline(trigger):
    trigger.is_enabled = False
    trigger.save()


def _restrict_senders(trigger):
    trigger.source_mode = "list"
    trigger.allowed_source_cidrs = ["203.0.113.0/24"]
    trigger.save()


@pytest.mark.django_db
class TestTriggerChangesPublishTheConfigsAfterCommit:
    """The `WebhookTrigger` signals: each change reaches the webhook service once the
    transaction commits, and a rolled-back change sends nothing."""

    @pytest.mark.parametrize(
        ("change", "served_paths"),
        [
            (_rename, {"invoices"}),
            (_switch_offline, set()),
            (_restrict_senders, {"orders"}),
            (_bin, set()),
            (_restore, {"orders"}),
            (_purge, set()),
        ],
        ids=["rename", "offline", "allowed-senders", "bin", "restore", "purge"],
    )
    def test_a_change_is_published_after_commit(
        self,
        default_org,
        redis_client_mock,
        django_capture_on_commit_callbacks,
        change,
        served_paths,
    ):
        trigger = _trigger(default_org, "orders")
        _in_recycle_bin_if_purging(trigger, change)
        redis_client_mock.publish.reset_mock()

        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            change(trigger)
        assert _config_messages(redis_client_mock) == []
        assert callbacks, "the change registered nothing to publish after commit"

        for callback in callbacks:
            callback()

        assert _published_config_ids(redis_client_mock) == {
            f"{default_org.id}:{path}" for path in served_paths
        }

    def test_creating_is_published_after_commit(
        self, default_org, redis_client_mock, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            trigger = _trigger(default_org, "orders")

        assert _published_config_ids(redis_client_mock) == {trigger.get_config_id()}

    @pytest.mark.parametrize(
        "change", [None, _rename, _bin, _purge], ids=["create", "rename", "bin", "purge"]
    )
    def test_a_rolled_back_change_publishes_nothing(
        self, default_org, redis_client_mock, django_capture_on_commit_callbacks, change
    ):
        trigger = _trigger(default_org, "orders") if change else None
        if change:
            _in_recycle_bin_if_purging(trigger, change)
        redis_client_mock.publish.reset_mock()

        with django_capture_on_commit_callbacks(execute=True):
            with pytest.raises(RuntimeError), transaction.atomic():
                if change is None:
                    _trigger(default_org, "orders")
                else:
                    change(trigger)
                raise RuntimeError("roll back")

        assert _config_messages(redis_client_mock) == []

    def test_stopping_the_legacy_url_publishes_although_it_saves_no_model(
        self, default_org, redis_client_mock, django_capture_on_commit_callbacks
    ):
        """The stop is a queryset update, which sends no signal: its own call publishes."""
        trigger = _trigger(default_org, "orders", legacy_path_route=True)
        redis_client_mock.publish.reset_mock()

        with django_capture_on_commit_callbacks(execute=True):
            assert WebhookTriggerService().stop_legacy_url(trigger) is True

        config_set = WebhookConfigData.model_validate_json(
            _config_messages(redis_client_mock)[-1]
        )
        assert [(config.config_id, config.legacy_path_route) for config in config_set.triggers] == [
            (f"{default_org.id}:orders", False)
        ]


@pytest.mark.django_db
class TestRenamedTriggerReachesTheWebhookService:
    def test_the_new_path_is_registered_and_the_old_one_dropped(
        self, auth_client, default_org, redis_client_mock, django_capture_on_commit_callbacks
    ):
        trigger = _trigger(default_org, "orders")

        with django_capture_on_commit_callbacks(execute=True):
            response = auth_client.patch(
                _trigger_url(trigger), {"path": "invoices"}, format="json"
            )

        assert response.status_code == 200, response.json()
        registered = _published_config_ids(redis_client_mock)
        assert f"{default_org.id}:invoices" in registered
        assert f"{default_org.id}:orders" not in registered


@pytest.mark.django_db
class TestRenamedTriggerReachesTelegram:
    """Telegram keeps calling the URL it was given, with the old path, which the webhook
    service stops serving at once: a rename registers the trigger's Telegram nodes again."""

    def test_a_telegram_node_on_the_trigger_is_registered_again(
        self, auth_client, default_org, redis_client_mock, mock_telegram_service
    ):
        trigger = _trigger(default_org, "orders")
        node = _telegram_node(default_org, trigger)
        mock_telegram_service.reset_mock()

        response = auth_client.patch(_trigger_url(trigger), {"path": "invoices"}, format="json")

        assert response.status_code == 200, response.json()
        assert "telegram_registration_warning" not in response.json()
        assert _registered_telegram_node_ids(mock_telegram_service) == [node.pk]

    def test_a_trigger_without_telegram_nodes_registers_nothing(
        self, auth_client, default_org, mock_telegram_service
    ):
        trigger = _trigger(default_org, "orders")

        response = auth_client.patch(_trigger_url(trigger), {"path": "invoices"}, format="json")

        assert response.status_code == 200, response.json()
        assert mock_telegram_service.call_count == 0

    def test_saving_the_trigger_without_a_new_path_registers_nothing(
        self, auth_client, default_org, redis_client_mock, mock_telegram_service
    ):
        trigger = _trigger(default_org, "orders")
        _telegram_node(default_org, trigger)
        mock_telegram_service.reset_mock()

        response = auth_client.patch(_trigger_url(trigger), {"path": "orders"}, format="json")

        assert response.status_code == 200, response.json()
        assert mock_telegram_service.call_count == 0

    def test_a_rename_with_a_new_telegram_secret_registers_each_node_once(
        self, auth_client, default_org, redis_client_mock, mock_telegram_service
    ):
        trigger = _trigger(default_org, "orders")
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
        trigger = _trigger(default_org, "orders")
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
class TestTelegramOrTwilioAuthWithoutPublicHttps:
    """update() saves the path before the auth, outside a transaction, so an auth the
    server cannot serve is refused before anything is saved or sent."""

    @pytest.mark.parametrize(
        ("auth_kind", "sends_secret", "expected_message"),
        [
            ("telegram", True, f"auth_kind: {TELEGRAM_NEEDS_PUBLIC_HTTPS}"),
            ("twilio", False, f"auth_kind: {TWILIO_NEEDS_PUBLIC_HTTPS}"),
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
        expected_message,
    ):
        trigger = _trigger(default_org, "orders")
        redis_client_mock.publish.reset_mock()
        payload = {"path": "invoices", "auth_kind": auth_kind}
        if sends_secret:
            payload["auth_secret_id"] = _make_secret(default_org, TELEGRAM_SECRET_TOKEN).id

        with django_capture_on_commit_callbacks(execute=True):
            response = auth_client.patch(_trigger_url(trigger), payload, format="json")

        assert response.status_code == 400, response.json()
        assert response.json()["message"] == expected_message
        trigger.refresh_from_db()
        assert trigger.path == "orders"
        assert not WebhookTriggerAuth.all_objects.filter(trigger=trigger).exists()
        assert _config_messages(redis_client_mock) == []

    def test_a_new_telegram_secret_alone_is_refused_on_the_secret_field(
        self, auth_client, default_org, server_without_public_https
    ):
        """The kind is the stored one, so the error goes on the field the request sent."""
        trigger = _trigger(default_org, "orders")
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
        assert response.json()["message"] == f"auth_secret_id: {TELEGRAM_NEEDS_PUBLIC_HTTPS}"
        trigger.refresh_from_db()
        assert trigger.path == "orders"
        assert WebhookTriggerAuth.objects.get(trigger=trigger).secret_id == current_secret.id

    def test_a_rename_that_sends_back_the_current_telegram_auth_is_accepted(
        self, auth_client, default_org, server_without_public_https
    ):
        """An edit form resends the auth it shows; an unchanged auth sets nothing."""
        trigger = _trigger(default_org, "orders")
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

    def test_a_trigger_with_telegram_auth_can_still_be_renamed(
        self, auth_client, default_org, server_without_public_https
    ):
        """Only a new Telegram or Twilio auth is refused: a trigger set up while the server
        had a public https address stays editable."""
        trigger = _trigger(default_org, "orders")
        WebhookTriggerAuth.objects.create(trigger=trigger, kind=WebhookTriggerAuthKind.TELEGRAM)

        response = auth_client.patch(_trigger_url(trigger), {"path": "invoices"}, format="json")

        assert response.status_code == 200, response.json()
        trigger.refresh_from_db()
        assert trigger.path == "invoices"


@pytest.mark.django_db
class TestTriggerAddress:
    def test_the_address_is_the_setting_and_needs_no_running_webhook_service(
        self, default_org, redis_client_mock
    ):
        """The address is the setting: the webhook service publishes no URL."""
        trigger = _trigger(default_org, "orders")

        assert WebhookTriggerService().get_public_base_url(trigger) == PUBLIC_BASE_URL

    def test_an_offline_trigger_keeps_its_address(self, default_org):
        trigger = _trigger(default_org, "orders", is_enabled=False)

        assert WebhookTriggerService().get_public_base_url(trigger) == PUBLIC_BASE_URL

    def test_a_trigger_in_the_recycle_bin_has_no_address(self, auth_client, default_org):
        trigger = _trigger(default_org, "orders", legacy_path_route=True)
        trigger.delete()
        binned = WebhookTrigger.all_objects.get(pk=trigger.pk)

        assert WebhookTriggerService().get_public_base_url(binned) is None

    def test_it_is_registered_with_the_webhook_service_under_the_id_django_filters_by(
        self, default_org
    ):
        """The webhook service echoes this id on every request; Django must recognise it."""
        trigger = _trigger(default_org, "orders")
        service = WebhookTriggerService()

        wire_config = service.converter_service.convert_webhook_trigger_to_pydantic(trigger)

        assert wire_config.config_id == trigger.get_config_id() == f"{default_org.id}:orders"
        assert service.get_trigger_filters(path="orders", config_id=wire_config.config_id) == {
            "webhook_trigger__path": "orders",
            "webhook_trigger__active": True,
            "webhook_trigger__is_enabled": True,
            "webhook_trigger__org_id": default_org.id,
        }


def _export_graph_with_trigger(org) -> dict:
    graph = Graph.objects.create(name="source-graph", org=org)
    trigger = _trigger(org, "orders")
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
class TestTriggerImport:
    """An imported trigger works at once: there is nothing left to configure."""

    def test_an_imported_trigger_is_served_in_the_importing_organization(
        self, default_org, other_org, redis_client_mock, django_capture_on_commit_callbacks
    ):
        export_data = _export_graph_with_trigger(default_org)
        assert all(
            "provider_type" not in trigger for trigger in export_data[EntityType.WEBHOOK_TRIGGER]
        )
        redis_client_mock.publish.reset_mock()

        with django_capture_on_commit_callbacks(execute=True):
            imported = _import_graph(export_data, other_org)

        assert imported.org_id == other_org.id
        assert WebhookTriggerService().get_public_base_url(imported) == PUBLIC_BASE_URL
        assert f"{other_org.id}:orders" in _published_config_ids(redis_client_mock)

    @pytest.mark.parametrize("version", [6, 7])
    @pytest.mark.parametrize("provider_type", ["ngrok", "localhost", "direct"])
    def test_a_file_exported_with_a_provider_imports_the_trigger(
        self, default_org, other_org, version, provider_type
    ):
        """A v6 file loses the key in the 6-to-7 conversion; a v7 file exported before
        providers were removed still carries it, and the import ignores it."""
        export_data = _export_graph_with_trigger(default_org)
        export_data["version"] = version
        for trigger in export_data[EntityType.WEBHOOK_TRIGGER]:
            trigger["provider_type"] = provider_type

        imported = _import_graph(convert_to_current_version(export_data), other_org)

        assert (imported.org_id, imported.path, imported.is_enabled, imported.active) == (
            other_org.id,
            "orders",
            True,
            True,
        )
        assert WebhookTriggerService().get_public_base_url(imported) == PUBLIC_BASE_URL
