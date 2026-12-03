"""Per-trigger webhook URLs and the end of the old one-segment URL.

A trigger is reached at `<base>/webhooks/<public_id hex>/<path>` (`live_url`).
A trigger that existed before that URL form also answers on `<base>/webhooks/<path>`
(`legacy_url`) until POST /api/webhook-triggers/{id}/stop-legacy-url/ ends it for good,
registering the trigger's Telegram bots at `live_url` as it does.
The webhook service routes by the `public_id` and `legacy_path_route` of the configs Django
publishes, so both must reach it. The stop action is permitted like an update: webhooks
UPDATE, plus flows USE when trigger nodes are attached; another org's trigger is a 404.
"""

import json
from unittest.mock import patch

import pytest
import requests
from django.conf import settings as django_settings
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework import status
from src.shared.models import WebhookConfigData

from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, PythonCode
from tables.models.graph_models import TelegramTriggerNode, WebhookTriggerNode
from tables.models.webhook_models import (
    DirectWebhookConfig,
    NgrokWebhookConfig,
    ProviderType,
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.services import telegram_trigger_service as telegram_trigger_module
from tables.services.secrets import secret_service
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.error_envelope import error_codes
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

PUBLIC_BASE_URL = "https://staff.example.com"
DENIED_CODE = "trigger_nodes_require_use_permission"
BOT_TOKEN = "123456789:AAHfakeBotTokenForLegacyUrlTests_xyz"
TELEGRAM_SECRET_TOKEN = "TelegramWebhookSecretForLegacyUrlTests01"


@pytest.fixture(autouse=True)
def public_base_url(settings):
    settings.WEBHOOK_PUBLIC_BASE_URL = PUBLIC_BASE_URL


def _direct_trigger(org, path: str, *, legacy_path_route: bool = False) -> WebhookTrigger:
    trigger = WebhookTrigger.objects.create(
        path=path, provider_type=ProviderType.DIRECT, org=org, legacy_path_route=legacy_path_route
    )
    DirectWebhookConfig.objects.create(trigger=trigger)
    return trigger


def _ngrok_trigger(org, path: str, *, legacy_path_route: bool = False) -> WebhookTrigger:
    trigger = WebhookTrigger.objects.create(
        path=path, provider_type=ProviderType.NGROK, org=org, legacy_path_route=legacy_path_route
    )
    NgrokWebhookConfig.objects.create(trigger=trigger, name="tunnel", domain="my.ngrok.app")
    return trigger


def _published_config_sets(redis_client_mock) -> list[WebhookConfigData]:
    """The config sets sent to the webhook service, oldest first."""
    return [
        WebhookConfigData.model_validate_json(call.kwargs["message"])
        for call in redis_client_mock.publish.call_args_list
        if call.kwargs.get("channel") == django_settings.REDIS_TUNNEL_CONFIG_CHANNEL
    ]


def _routing_of(config_set: WebhookConfigData) -> set[tuple[str, str, str, bool]]:
    """(provider id, public id, path, legacy route) of every config in the set."""
    return {
        (config.unique_id, config.public_id, config.name, config.legacy_path_route)
        for config in [*config_set.ngrok_configs, *config_set.direct_configs]
    }


def _stop_url(trigger) -> str:
    return reverse("webhooktrigger-stop-legacy-url", args=[trigger.id])


@pytest.mark.django_db
class TestPublishedConfigs:
    def test_each_config_carries_its_trigger_id_and_legacy_route(
        self, acme, beta, redis_client_mock
    ):
        """Two organizations' triggers on one path: the trigger id tells their URLs apart."""
        acme_trigger = _direct_trigger(acme, "orders", legacy_path_route=True)
        beta_trigger = _ngrok_trigger(beta, "orders")

        assert WebhookTriggerService().register_webhooks() is True

        [config_set] = _published_config_sets(redis_client_mock)
        assert _routing_of(config_set) == {
            (f"direct:{acme.id}:orders", acme_trigger.public_id.hex, "orders", True),
            (f"ngrok:{beta.id}:orders", beta_trigger.public_id.hex, "orders", False),
        }

    def test_the_query_count_does_not_grow_with_the_number_of_triggers(
        self, acme, redis_client_mock
    ):
        _direct_trigger(acme, "first")
        _ngrok_trigger(acme, "second")
        with CaptureQueriesContext(connection) as two_triggers:
            WebhookTriggerService().register_webhooks()

        for index in range(4):
            _direct_trigger(acme, f"direct-{index}")
            _ngrok_trigger(acme, f"ngrok-{index}")
        with CaptureQueriesContext(connection) as ten_triggers:
            WebhookTriggerService().register_webhooks()

        assert len(ten_triggers) == len(two_triggers)


@pytest.mark.django_db
class TestTriggerUrls:
    def test_live_url_carries_the_trigger_id_and_legacy_url_only_a_legacy_trigger(
        self, client_as, admin_acme, acme
    ):
        legacy = _direct_trigger(acme, "legacy-orders", legacy_path_route=True)
        current = _direct_trigger(acme, "orders")
        client = client_as(admin_acme)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

        response = client.get(reverse("webhooktrigger-list"))

        assert response.status_code == status.HTTP_200_OK, response.content
        urls = {
            row["id"]: (
                row["public_id"],
                row["live_url"],
                row["legacy_url"],
                row["legacy_path_route"],
            )
            for row in response.json()["results"]
        }
        assert urls == {
            legacy.id: (
                legacy.public_id.hex,
                f"{PUBLIC_BASE_URL}/webhooks/{legacy.public_id.hex}/legacy-orders",
                f"{PUBLIC_BASE_URL}/webhooks/legacy-orders",
                True,
            ),
            current.id: (
                current.public_id.hex,
                f"{PUBLIC_BASE_URL}/webhooks/{current.public_id.hex}/orders",
                None,
                False,
            ),
        }

    def test_two_organizations_triggers_on_one_path_get_different_urls(
        self, client_as, admin_acme, acme, beta
    ):
        acme_trigger = _direct_trigger(acme, "orders")
        beta_trigger = _direct_trigger(beta, "orders")
        client = client_as(admin_acme)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

        response = client.get(reverse("webhooktrigger-detail", args=[acme_trigger.id]))

        assert response.status_code == status.HTTP_200_OK, response.content
        assert response.json()["live_url"] == (
            f"{PUBLIC_BASE_URL}/webhooks/{acme_trigger.public_id.hex}/orders"
        )
        assert acme_trigger.public_id != beta_trigger.public_id

    def test_the_list_query_count_does_not_grow_with_the_triggers(
        self, client_as, admin_acme, acme
    ):
        client = client_as(admin_acme)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
        _direct_trigger(acme, "first")
        with CaptureQueriesContext(connection) as one_trigger:
            client.get(reverse("webhooktrigger-list"))

        for index in range(5):
            _direct_trigger(acme, f"more-{index}", legacy_path_route=index % 2 == 0)
        with CaptureQueriesContext(connection) as six_triggers:
            response = client.get(reverse("webhooktrigger-list"))

        assert response.status_code == status.HTTP_200_OK
        assert len(response.json()["results"]) == 6
        assert len(six_triggers) == len(one_trigger)


@pytest.mark.django_db
class TestStopLegacyUrl:
    @pytest.fixture
    def admin_client(self, client_as, admin_acme, acme):
        client = client_as(admin_acme)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
        return client

    def test_stopping_clears_the_flag_and_tells_the_webhook_service(
        self, admin_client, acme, redis_client_mock, django_capture_on_commit_callbacks
    ):
        trigger = _direct_trigger(acme, "orders", legacy_path_route=True)

        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(_stop_url(trigger))

        assert response.status_code == status.HTTP_200_OK, response.content
        body = response.json()
        assert body["id"] == trigger.id
        assert body["legacy_path_route"] is False
        assert body["legacy_url"] is None
        assert body["live_url"] == f"{PUBLIC_BASE_URL}/webhooks/{trigger.public_id.hex}/orders"
        trigger.refresh_from_db()
        assert trigger.legacy_path_route is False
        [config_set] = _published_config_sets(redis_client_mock)
        assert _routing_of(config_set) == {
            (f"direct:{acme.id}:orders", trigger.public_id.hex, "orders", False)
        }

    def test_a_second_call_changes_nothing_and_answers_the_same(
        self, admin_client, acme, redis_client_mock, django_capture_on_commit_callbacks
    ):
        trigger = _direct_trigger(acme, "orders", legacy_path_route=True)
        with django_capture_on_commit_callbacks(execute=True):
            first = admin_client.post(_stop_url(trigger))

        with django_capture_on_commit_callbacks(execute=True):
            second = admin_client.post(_stop_url(trigger))

        assert second.status_code == status.HTTP_200_OK, second.content
        assert second.json() == first.json()
        assert len(_published_config_sets(redis_client_mock)) == 1

    def test_a_trigger_that_never_had_the_old_url_is_a_no_op(
        self, admin_client, acme, redis_client_mock, django_capture_on_commit_callbacks
    ):
        trigger = _direct_trigger(acme, "orders")

        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(_stop_url(trigger))

        assert response.status_code == status.HTTP_200_OK, response.content
        assert response.json()["legacy_path_route"] is False
        assert _published_config_sets(redis_client_mock) == []

    def test_a_viewer_without_update_permission_gets_403(
        self, client_as, viewer_only, acme, redis_client_mock
    ):
        trigger = _direct_trigger(acme, "orders", legacy_path_route=True)
        client = client_as(viewer_only)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

        response = client.post(_stop_url(trigger))

        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        trigger.refresh_from_db()
        assert trigger.legacy_path_route is True
        assert _published_config_sets(redis_client_mock) == []

    def test_another_organizations_trigger_is_404(self, admin_client, beta, redis_client_mock):
        trigger = _direct_trigger(beta, "orders", legacy_path_route=True)

        response = admin_client.post(_stop_url(trigger))

        assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
        trigger.refresh_from_db()
        assert trigger.legacy_path_route is True
        assert _published_config_sets(redis_client_mock) == []

    def test_with_trigger_nodes_attached_it_needs_flows_use_like_an_update(
        self, custom_role_client, acme, redis_client_mock, mock_telegram_service
    ):
        trigger = _direct_trigger(acme, "orders", legacy_path_route=True)
        graph = Graph.objects.create(name="Inbound orders", org=acme)
        WebhookTriggerNode.objects.create(
            graph=graph,
            node_name="Incoming",
            webhook_trigger=trigger,
            python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
        )
        webhooks_editor = custom_role_client(
            acme,
            {
                ResourceType.WEBHOOKS: Permission.READ | Permission.UPDATE,
                ResourceType.FLOWS: Permission.READ,
            },
            "stop-legacy-no-use",
        )
        redis_client_mock.publish.reset_mock()

        stop = webhooks_editor.post(_stop_url(trigger))
        update = webhooks_editor.patch(
            reverse("webhooktrigger-detail", args=[trigger.id]), {"path": "renamed"}, format="json"
        )

        assert (stop.status_code, update.status_code) == (status.HTTP_403_FORBIDDEN,) * 2
        assert error_codes(stop.json()) == error_codes(update.json()) == [DENIED_CODE]
        trigger.refresh_from_db()
        assert trigger.legacy_path_route is True
        assert _published_config_sets(redis_client_mock) == []

    def test_with_trigger_nodes_attached_a_caller_with_flows_use_stops_it(
        self, custom_role_client, acme, redis_client_mock, mock_telegram_service
    ):
        trigger = _direct_trigger(acme, "orders", legacy_path_route=True)
        WebhookTriggerNode.objects.create(
            graph=Graph.objects.create(name="Inbound orders", org=acme),
            node_name="Incoming",
            webhook_trigger=trigger,
            python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
        )
        runner = custom_role_client(
            acme,
            {
                ResourceType.WEBHOOKS: Permission.READ | Permission.UPDATE,
                ResourceType.FLOWS: Permission.READ | Permission.USE,
            },
            "stop-legacy-use",
        )

        response = runner.post(_stop_url(trigger))

        assert response.status_code == status.HTTP_200_OK, response.content
        trigger.refresh_from_db()
        assert trigger.legacy_path_route is False


def _bot_registered_at_the_old_url(org, path: str) -> TelegramTriggerNode:
    """A legacy trigger whose Telegram bot was registered at /webhooks/<path>/ before the
    upgrade, as nothing has registered it again since."""
    trigger = _direct_trigger(org, path, legacy_path_route=True)
    WebhookTriggerService().set_trigger_auth_secret(
        trigger,
        secret=secret_service.create(
            text=TELEGRAM_SECRET_TOKEN, org=org, name=f"{path}-telegram-secret"
        ),
        kind=WebhookTriggerAuthKind.TELEGRAM,
    )
    with patch.object(TelegramTriggerService, "register_telegram_trigger"):
        node = TelegramTriggerNode.objects.create(
            node_name="bot",
            graph=Graph.objects.create(name=f"Telegram {path}", org=org),
            webhook_trigger=trigger,
            telegram_bot_api_key_secret=secret_service.create(
                text=BOT_TOKEN, org=org, name=f"{path}-bot-secret"
            ),
        )
    auth = WebhookTriggerAuth.objects.get(trigger=trigger)
    auth.registered_webhook_url = f"{PUBLIC_BASE_URL}/webhooks/{path}/"
    auth.registered_bot_api_key_secret_id = node.telegram_bot_api_key_secret_id
    auth.registered_secret_id = auth.secret_id
    auth.save()
    return node


@pytest.fixture
def telegram_api(monkeypatch):
    """Fake Telegram Bot API: records (endpoint, params) of every call and answers with
    `telegram_api.status_code` (200 by default)."""

    class FakeTelegramApi:
        status_code = 200
        calls: list[tuple[str, dict | None]] = []

    def request(method, url, params=None, timeout=None):
        FakeTelegramApi.calls.append((url.rsplit("/", 1)[-1], params))
        response = requests.Response()
        response.status_code = FakeTelegramApi.status_code
        response.reason = "Telegram Test Reason"
        response.url = url
        response._content = json.dumps({"ok": True, "result": True}).encode()
        return response

    FakeTelegramApi.calls = []
    monkeypatch.setattr(telegram_trigger_module.requests, "request", request)
    monkeypatch.setattr(telegram_trigger_module.time, "sleep", lambda seconds: None)
    return FakeTelegramApi


@pytest.mark.django_db
class TestStopLegacyUrlMovesTelegramBots:
    """Bots registered before the upgrade still call the old URL; stopping it must point
    them at the trigger's URL, or they are cut off with no sign."""

    @pytest.fixture
    def admin_client(self, client_as, admin_acme, acme):
        client = client_as(admin_acme)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
        return client

    def test_the_bot_is_registered_at_the_trigger_url_once(
        self,
        admin_client,
        acme,
        redis_client_mock,
        telegram_api,
        django_capture_on_commit_callbacks,
    ):
        node = _bot_registered_at_the_old_url(acme, "orders")
        trigger = node.webhook_trigger
        new_callback_url = f"{PUBLIC_BASE_URL}/webhooks/{trigger.public_id.hex}/orders/"

        with django_capture_on_commit_callbacks(execute=True):
            first = admin_client.post(_stop_url(trigger))
        with django_capture_on_commit_callbacks(execute=True):
            second = admin_client.post(_stop_url(trigger))

        assert first.status_code == status.HTTP_200_OK, first.content
        assert "telegram_registration_warning" not in first.json()
        assert second.status_code == status.HTTP_200_OK, second.content
        assert telegram_api.calls == [
            ("setWebhook", {"url": new_callback_url, "secret_token": TELEGRAM_SECRET_TOKEN})
        ]
        assert (
            WebhookTriggerAuth.objects.get(trigger=trigger).registered_webhook_url
            == new_callback_url
        )

    def test_a_failed_registration_keeps_the_stop_and_answers_200_with_a_warning(
        self,
        admin_client,
        acme,
        redis_client_mock,
        telegram_api,
        django_capture_on_commit_callbacks,
    ):
        node = _bot_registered_at_the_old_url(acme, "orders")
        trigger = node.webhook_trigger
        telegram_api.status_code = 401

        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(_stop_url(trigger))

        assert response.status_code == status.HTTP_200_OK, response.content
        body = response.json()
        assert body["legacy_path_route"] is False
        assert body["telegram_registration_warning"].startswith(
            "Stopping the old URL was saved, but re-registering it with Telegram failed for "
            f"one or more nodes and will need to be retried: node {node.pk}: "
        )
        assert BOT_TOKEN not in body["telegram_registration_warning"]
        trigger.refresh_from_db()
        assert trigger.legacy_path_route is False
        assert (
            WebhookTriggerAuth.objects.get(trigger=trigger).registered_webhook_url
            == f"{PUBLIC_BASE_URL}/webhooks/orders/"
        )
