"""The Online / Offline switch of a webhook trigger (`is_enabled`).

An offline trigger is left out of the config set sent to the webhook service (so its URLs
answer 404), starts no flow even for an event already in flight, keeps showing its URL,
and blocks Telegram registration. It is written like any other
trigger field: webhooks UPDATE, plus flows USE when trigger nodes are attached; another
organization's trigger is a 404. Switching back on serves the same URL again and registers
the attached Telegram nodes with what changed while offline.
"""

import json
from unittest.mock import patch

import pytest
import requests
from django.conf import settings as django_settings
from django.urls import reverse
from rest_framework import status
from src.shared.models import (
    TRIGGER_CONFIG_CHANNEL,
    GraphData,
    SessionData,
    WebhookConfigData,
    trigger_config_id,
)

from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, PythonCode
from tables.models.graph_models import TelegramTriggerNode, WebhookTriggerNode
from tables.models.session_models import Session
from tables.models.webhook_models import (
    RealtimeChannel,
    TwilioChannel,
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.services import telegram_trigger_service as telegram_trigger_module
from tables.services.secrets import secret_service
from tables.services.session_manager_service import SessionManagerService
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.error_envelope import error_codes
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

PUBLIC_BASE_URL = "https://staff.example.com"
DENIED_CODE = "trigger_nodes_require_use_permission"
BOT_TOKEN = "123456789:AAHfakeBotTokenForOnlineSwitchTests"
TELEGRAM_SECRET_TOKEN = "TelegramWebhookSecretForOnlineSwitch01"
ROTATED_TELEGRAM_SECRET_TOKEN = "RotatedTelegramSecretForOnlineSwitch02"
OFFLINE_BLOCKER = {
    "code": "webhook_trigger_offline",
    "message": "This node's webhook trigger is offline.",
}


@pytest.fixture(autouse=True)
def public_base_url(settings):
    settings.WEBHOOK_PUBLIC_BASE_URL = PUBLIC_BASE_URL


@pytest.fixture
def admin_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


def _trigger(org, path: str, **fields) -> WebhookTrigger:
    return WebhookTrigger.objects.create(path=path, org=org, **fields)


def _detail_url(trigger) -> str:
    return reverse("webhooktrigger-detail", args=[trigger.id])


def _published_config_sets(redis_client_mock) -> list[WebhookConfigData]:
    """The config sets sent to the webhook service, oldest first."""
    return [
        WebhookConfigData.model_validate_json(call.kwargs["message"])
        for call in redis_client_mock.publish.call_args_list
        if call.kwargs.get("channel") == TRIGGER_CONFIG_CHANNEL
    ]


def _routing_of(config_set: WebhookConfigData) -> set[tuple[str, str, str, bool]]:
    """(config id, public id, path, legacy route) of every config in the set."""
    return {
        (config.config_id, config.public_id, config.path, config.legacy_path_route)
        for config in config_set.triggers
    }


def _routing_entry(trigger: WebhookTrigger) -> tuple[str, str, str, bool]:
    return (
        trigger_config_id(trigger.org_id, trigger.path),
        trigger.public_id.hex,
        trigger.path,
        trigger.legacy_path_route,
    )


@pytest.mark.django_db
class TestPublishedConfigSet:
    def test_offline_triggers_are_left_out_and_come_back_on_the_same_url(
        self, acme, redis_client_mock
    ):
        online = _trigger(acme, "always-on")
        legacy = _trigger(acme, "orders", is_enabled=False, legacy_path_route=True)
        offline = _trigger(acme, "refunds", is_enabled=False)

        WebhookTriggerService().register_webhooks()
        WebhookTrigger.objects.filter(pk__in=[legacy.pk, offline.pk]).update(is_enabled=True)
        WebhookTriggerService().register_webhooks()

        offline_set, online_set = _published_config_sets(redis_client_mock)[-2:]
        assert _routing_of(offline_set) == {_routing_entry(online)}
        assert _routing_of(online_set) == {
            _routing_entry(online),
            _routing_entry(legacy),
            _routing_entry(offline),
        }


@pytest.mark.django_db
class TestSwitchThroughTheApi:
    def test_a_new_trigger_is_online_by_default(self, admin_client, redis_client_mock):
        response = admin_client.post(
            reverse("webhooktrigger-list"),
            {"path": "orders"},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        assert response.json()["is_enabled"] is True
        assert WebhookTrigger.objects.get(pk=response.json()["id"]).is_enabled is True

    def test_switching_a_trigger_does_not_move_it_in_the_list(
        self, admin_client, acme, redis_client_mock
    ):
        triggers = [_trigger(acme, path) for path in ("first", "second", "third")]

        def listed_paths() -> list[str]:
            body = admin_client.get(reverse("webhooktrigger-list")).json()
            rows = body["results"] if isinstance(body, dict) else body
            return [row["path"] for row in rows]

        for is_enabled in (False, True):
            response = admin_client.patch(
                _detail_url(triggers[0]), {"is_enabled": is_enabled}, format="json"
            )
            assert response.status_code == status.HTTP_200_OK, response.content
            assert listed_paths() == ["first", "second", "third"]

    def test_switching_alone_publishes_the_set_after_commit(
        self, admin_client, acme, redis_client_mock, django_capture_on_commit_callbacks
    ):
        trigger = _trigger(acme, "orders")
        redis_client_mock.publish.reset_mock()

        with django_capture_on_commit_callbacks(execute=True):
            offline = admin_client.patch(_detail_url(trigger), {"is_enabled": False}, format="json")
        sets_after_offline = _published_config_sets(redis_client_mock)
        with django_capture_on_commit_callbacks(execute=True):
            online = admin_client.patch(_detail_url(trigger), {"is_enabled": True}, format="json")

        assert offline.status_code == status.HTTP_200_OK, offline.content
        assert online.status_code == status.HTTP_200_OK, online.content
        assert (offline.json()["is_enabled"], online.json()["is_enabled"]) == (False, True)
        assert [_routing_of(config_set) for config_set in sets_after_offline] == [set()]
        assert [
            _routing_of(config_set) for config_set in _published_config_sets(redis_client_mock)
        ] == [set(), {_routing_entry(trigger)}]

    def test_an_offline_trigger_keeps_showing_its_url(
        self, admin_client, acme, redis_client_mock
    ):
        trigger = _trigger(acme, "orders")

        response = admin_client.patch(_detail_url(trigger), {"is_enabled": False}, format="json")

        assert response.status_code == status.HTTP_200_OK, response.content
        assert (response.json()["is_enabled"], response.json()["live_url"]) == (
            False,
            f"{PUBLIC_BASE_URL}/webhooks/{trigger.public_id.hex}/orders",
        )

    def test_an_update_that_leaves_the_switch_out_keeps_the_trigger_offline_and_unpublished(
        self, admin_client, acme, redis_client_mock, django_capture_on_commit_callbacks
    ):
        trigger = _trigger(acme, "orders", is_enabled=False)
        redis_client_mock.publish.reset_mock()

        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.put(_detail_url(trigger), {"path": "orders"}, format="json")

        assert response.status_code == status.HTTP_200_OK, response.content
        assert response.json()["is_enabled"] is False
        trigger.refresh_from_db()
        assert trigger.is_enabled is False
        published = _published_config_sets(redis_client_mock)
        assert published
        assert all(_routing_of(config_set) == set() for config_set in published)

    def test_a_trigger_created_offline_is_published_nowhere_and_shows_its_url(
        self, admin_client, redis_client_mock, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(
                reverse("webhooktrigger-list"),
                {"path": "orders", "is_enabled": False},
                format="json",
            )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        trigger = WebhookTrigger.objects.get(pk=response.json()["id"])
        assert (response.json()["is_enabled"], response.json()["live_url"]) == (
            False,
            f"{PUBLIC_BASE_URL}/webhooks/{trigger.public_id.hex}/orders",
        )
        published = _published_config_sets(redis_client_mock)
        assert published
        assert all(_routing_of(config_set) == set() for config_set in published)


@pytest.mark.django_db
class TestWhoMaySwitch:
    def test_a_viewer_gets_403_and_nothing_changes(
        self, client_as, viewer_only, acme, redis_client_mock
    ):
        trigger = _trigger(acme, "orders")
        client = client_as(viewer_only)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
        redis_client_mock.publish.reset_mock()

        response = client.patch(_detail_url(trigger), {"is_enabled": False}, format="json")

        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        trigger.refresh_from_db()
        assert trigger.is_enabled is True
        assert _published_config_sets(redis_client_mock) == []

    def test_another_organizations_trigger_is_404(self, admin_client, beta, redis_client_mock):
        trigger = _trigger(beta, "orders")
        redis_client_mock.publish.reset_mock()

        response = admin_client.patch(_detail_url(trigger), {"is_enabled": False}, format="json")

        assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
        trigger.refresh_from_db()
        assert trigger.is_enabled is True
        assert _published_config_sets(redis_client_mock) == []

    @pytest.mark.parametrize(
        ("flows_permission", "expected_status"),
        [
            (Permission.READ, status.HTTP_403_FORBIDDEN),
            (Permission.READ | Permission.USE, status.HTTP_200_OK),
        ],
        ids=["without-flows-use", "with-flows-use"],
    )
    def test_with_trigger_nodes_attached_it_needs_flows_use(
        self, custom_role_client, acme, redis_client_mock, flows_permission, expected_status
    ):
        trigger = _trigger(acme, "orders")
        WebhookTriggerNode.objects.create(
            graph=Graph.objects.create(name="Inbound orders", org=acme),
            node_name="Incoming",
            webhook_trigger=trigger,
            python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
        )
        client = custom_role_client(
            acme,
            {
                ResourceType.WEBHOOKS: Permission.READ | Permission.UPDATE,
                ResourceType.FLOWS: flows_permission,
            },
            f"online-switch-{expected_status}",
        )

        response = client.patch(_detail_url(trigger), {"is_enabled": False}, format="json")

        assert response.status_code == expected_status, response.content
        if expected_status == status.HTTP_403_FORBIDDEN:
            assert error_codes(response.json()) == [DENIED_CODE]
        trigger.refresh_from_db()
        assert trigger.is_enabled is (expected_status == status.HTTP_403_FORBIDDEN)


@pytest.mark.django_db
class TestRecycleBin:
    def test_a_restored_offline_trigger_stays_offline_and_unpublished(
        self, admin_client, acme, redis_client_mock, django_capture_on_commit_callbacks
    ):
        trigger = _trigger(acme, "orders", is_enabled=False)

        with django_capture_on_commit_callbacks(execute=True):
            assert admin_client.delete(_detail_url(trigger)).status_code == 204
        redis_client_mock.publish.reset_mock()
        with django_capture_on_commit_callbacks(execute=True):
            restored = admin_client.post(f"/api/webhook-triggers/{trigger.pk}/restore/")

        assert restored.status_code == status.HTTP_200_OK, restored.content
        trigger.refresh_from_db()
        assert (trigger.active, trigger.is_enabled) == (True, False)
        published = _published_config_sets(redis_client_mock)
        assert published
        assert all(_routing_of(config_set) == set() for config_set in published)


def _empty_session_data() -> SessionData:
    """Real session data with an empty graph: only whether a session starts is under test."""
    return SessionData(
        id=1,
        org_id=1,
        audit_retention_days=0,
        graph=GraphData(name="stub", entrypoint="__end__", end_node=None),
    )


@pytest.fixture
def session_publishing_stubbed(monkeypatch):
    """Keep run_session's own records but skip building and publishing the session data."""
    session_manager = SessionManagerService()
    monkeypatch.setattr(
        session_manager, "create_session_data", lambda session, **kwargs: _empty_session_data()
    )
    monkeypatch.setattr(
        session_manager.redis_service, "publish_session_data", lambda session_data, **kwargs: 2
    )


@pytest.mark.django_db
class TestEventsForAnOfflineTrigger:
    """An event the webhook service accepted just before the switch must start nothing."""

    def test_a_webhook_event_starts_no_flow_while_offline_and_one_once_back_online(
        self, default_org, redis_client_mock, session_publishing_stubbed
    ):
        trigger = _trigger(default_org, "orders", is_enabled=False)
        graph = Graph.objects.create(name="Inbound orders", org=default_org)
        WebhookTriggerNode.objects.create(
            graph=graph,
            node_name="Incoming",
            webhook_trigger=trigger,
            python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
        )
        config_id = trigger_config_id(default_org.id, "orders")

        WebhookTriggerService().handle_webhook_trigger("orders", {"m": 1}, config_id)
        sessions_while_offline = Session.objects.filter(graph=graph).count()
        WebhookTrigger.objects.filter(pk=trigger.pk).update(is_enabled=True)
        WebhookTriggerService().handle_webhook_trigger("orders", {"m": 1}, config_id)

        assert sessions_while_offline == 0
        assert Session.objects.filter(graph=graph).count() == 1

    def test_a_telegram_event_starts_no_flow_while_offline_and_one_once_back_online(
        self, default_org, redis_client_mock, session_publishing_stubbed, telegram_api
    ):
        trigger = _trigger(default_org, "bot", is_enabled=False)
        graph = Graph.objects.create(name="Support bot", org=default_org)
        TelegramTriggerNode.objects.create(node_name="bot", graph=graph, webhook_trigger=trigger)
        config_id = trigger_config_id(default_org.id, "bot")

        TelegramTriggerService().handle_telegram_trigger("bot", {"m": 1}, config_id)
        sessions_while_offline = Session.objects.filter(graph=graph).count()
        WebhookTrigger.objects.filter(pk=trigger.pk).update(is_enabled=True)
        TelegramTriggerService().handle_telegram_trigger("bot", {"m": 1}, config_id)

        assert sessions_while_offline == 0
        assert Session.objects.filter(graph=graph).count() == 1


@pytest.fixture
def telegram_api(monkeypatch):
    """Fake Telegram Bot API: records the endpoint of every call; getWebhookInfo answers
    with `telegram_api.registered_url`. An accepted setWebhook stores its URL and secret
    token as Telegram's current webhook; `rejects_set_webhook` makes it answer `ok: false`.
    `before_set_webhook`, when set, is called with the parameters of each setWebhook."""

    class FakeTelegramApi:
        registered_url = ""
        registered_secret_token: str | None = None
        rejects_set_webhook = False
        before_set_webhook = None
        endpoints: list[str] = []

        @classmethod
        def set_webhook_count(cls) -> int:
            return cls.endpoints.count("setWebhook")

    def request(method, url, params=None, timeout=None):
        endpoint = url.rsplit("/", 1)[-1]
        FakeTelegramApi.endpoints.append(endpoint)
        body = {"ok": True, "result": True}
        if endpoint == "getWebhookInfo":
            body["result"] = {"url": FakeTelegramApi.registered_url, "pending_update_count": 0}
        elif endpoint == "setWebhook":
            if FakeTelegramApi.before_set_webhook is not None:
                FakeTelegramApi.before_set_webhook(params)
            if FakeTelegramApi.rejects_set_webhook:
                body = {"ok": False, "error_code": 400}
            else:
                FakeTelegramApi.registered_url = params["url"]
                FakeTelegramApi.registered_secret_token = params["secret_token"]
        response = requests.Response()
        response.status_code = 200
        response.url = url
        response._content = json.dumps(body).encode()
        return response

    FakeTelegramApi.endpoints = []
    monkeypatch.setattr(telegram_trigger_module.requests, "request", request)
    monkeypatch.setattr(telegram_trigger_module.time, "sleep", lambda seconds: None)
    return FakeTelegramApi


def _telegram_node_on(trigger: WebhookTrigger) -> TelegramTriggerNode:
    """A fully configured Telegram node; saving it registers it unless something blocks."""
    org = trigger.org
    WebhookTriggerService().set_trigger_auth_secret(
        trigger,
        secret=secret_service.create(
            text=TELEGRAM_SECRET_TOKEN, org=org, name=f"{trigger.path}-telegram-secret"
        ),
        kind=WebhookTriggerAuthKind.TELEGRAM,
    )
    return TelegramTriggerNode.objects.create(
        node_name="bot",
        graph=Graph.objects.create(name=f"Telegram {trigger.path}", org=org),
        webhook_trigger=trigger,
        telegram_bot_api_key_secret=secret_service.create(
            text=BOT_TOKEN, org=org, name=f"{trigger.path}-bot-secret"
        ),
    )


def _callback_url(base_url: str, trigger: WebhookTrigger) -> str:
    return f"{base_url}/webhooks/{trigger.public_id.hex}/{trigger.path}/"


@pytest.mark.django_db
class TestTelegramOnAnOfflineTrigger:
    def test_saving_the_node_does_not_call_telegram(self, acme, redis_client_mock, telegram_api):
        _telegram_node_on(_trigger(acme, "bot", is_enabled=False))

        assert telegram_api.endpoints == []

    def test_webhook_info_reports_the_blocker_and_the_trigger_keeps_its_address(
        self, admin_client, acme, redis_client_mock, telegram_api
    ):
        trigger = _trigger(acme, "bot", is_enabled=False)
        node = _telegram_node_on(trigger)
        telegram_api.registered_url = _callback_url(PUBLIC_BASE_URL, trigger)
        info_url = reverse("telegramtriggernode-webhook-info", args=[node.id])

        offline = admin_client.get(info_url)
        WebhookTrigger.objects.filter(pk=trigger.pk).update(is_enabled=True)
        online = admin_client.get(info_url)

        assert offline.status_code == status.HTTP_200_OK, offline.content
        assert offline.json()["registration_blocker"] == OFFLINE_BLOCKER
        assert offline.json()["expected_url"] == _callback_url(PUBLIC_BASE_URL, trigger)
        assert offline.json()["is_match"] is True
        assert online.json()["registration_blocker"] is None

    def test_a_trigger_in_the_recycle_bin_is_reported_as_binned_before_offline(
        self, admin_client, acme, redis_client_mock, telegram_api
    ):
        trigger = _trigger(acme, "bot", is_enabled=False)
        node = _telegram_node_on(trigger)
        trigger.delete()

        response = admin_client.get(reverse("telegramtriggernode-webhook-info", args=[node.id]))

        assert response.status_code == status.HTTP_200_OK, response.content
        assert response.json()["registration_blocker"]["code"] == (
            "webhook_trigger_in_recycle_bin"
        )

    def test_registering_is_refused_with_the_blocker_without_calling_telegram(
        self, admin_client, acme, redis_client_mock, telegram_api
    ):
        node = _telegram_node_on(_trigger(acme, "bot", is_enabled=False))

        response = admin_client.post(
            reverse("telegramtriggernode-register-webhook", args=[node.id])
        )

        assert response.status_code == status.HTTP_409_CONFLICT, response.content
        (error,) = response.json()["errors"]
        assert error["code"] == "telegram_registration_blocked"
        assert error["context"] == {"registration_blocker": OFFLINE_BLOCKER}
        assert telegram_api.endpoints == []


@pytest.fixture
def patch_trigger(admin_client, django_capture_on_commit_callbacks):
    """PATCH the trigger as an admin and run its on-commit callbacks, as a real request does."""

    def patch_(trigger: WebhookTrigger, body: dict):
        with django_capture_on_commit_callbacks(execute=True):
            return admin_client.patch(_detail_url(trigger), body, format="json")

    return patch_


def _rotated_telegram_secret(trigger: WebhookTrigger):
    return secret_service.create(
        text=ROTATED_TELEGRAM_SECRET_TOKEN, org=trigger.org, name=f"{trigger.path}-rotated"
    )


def _telegram_registration_of(trigger: WebhookTrigger) -> tuple[str | None, int | None]:
    """(URL, secret id) EpicStaff last registered with Telegram for this trigger."""
    auth = WebhookTriggerAuth.objects.get(trigger=trigger)
    return auth.registered_webhook_url, auth.registered_secret_id


@pytest.mark.django_db
class TestTelegramWhenSwitchedBackOnline:
    """Changes saved while offline cannot reach Telegram (the trigger is not served), so
    switching back on must register them; a registration that is still current is kept."""

    def test_a_secret_rotated_while_offline_reaches_telegram_on_going_online(
        self, patch_trigger, acme, redis_client_mock, telegram_api
    ):
        trigger = _trigger(acme, "bot")
        _telegram_node_on(trigger)
        rotated_secret = _rotated_telegram_secret(trigger)

        patch_trigger(trigger, {"is_enabled": False})
        rotated = patch_trigger(trigger, {"auth_secret_id": rotated_secret.id})
        token_while_offline = telegram_api.registered_secret_token
        online = patch_trigger(trigger, {"is_enabled": True})

        assert rotated.status_code == status.HTTP_200_OK, rotated.content
        assert token_while_offline == TELEGRAM_SECRET_TOKEN
        assert online.status_code == status.HTTP_200_OK, online.content
        assert "telegram_registration_warning" not in online.json()
        assert telegram_api.registered_secret_token == ROTATED_TELEGRAM_SECRET_TOKEN
        assert _telegram_registration_of(trigger) == (
            _callback_url(PUBLIC_BASE_URL, trigger),
            rotated_secret.id,
        )

    def test_a_path_renamed_while_offline_reaches_telegram_on_going_online(
        self, patch_trigger, acme, redis_client_mock, telegram_api
    ):
        trigger = _trigger(acme, "bot")
        _telegram_node_on(trigger)

        patch_trigger(trigger, {"is_enabled": False})
        patch_trigger(trigger, {"path": "support-bot"})
        url_while_offline = telegram_api.registered_url
        online = patch_trigger(trigger, {"is_enabled": True})

        trigger.refresh_from_db()
        assert online.status_code == status.HTTP_200_OK, online.content
        assert url_while_offline.endswith("/bot/")
        assert telegram_api.registered_url == _callback_url(PUBLIC_BASE_URL, trigger)
        assert trigger.path == "support-bot"

    def test_a_node_created_while_offline_is_registered_on_going_online(
        self, patch_trigger, acme, redis_client_mock, telegram_api
    ):
        trigger = _trigger(acme, "bot", is_enabled=False)
        _telegram_node_on(trigger)

        online = patch_trigger(trigger, {"is_enabled": True})

        assert online.status_code == status.HTTP_200_OK, online.content
        assert telegram_api.registered_url == _callback_url(PUBLIC_BASE_URL, trigger)
        assert telegram_api.registered_secret_token == TELEGRAM_SECRET_TOKEN

    def test_a_registration_still_current_is_not_sent_again(
        self, patch_trigger, acme, redis_client_mock, telegram_api
    ):
        trigger = _trigger(acme, "bot")
        _telegram_node_on(trigger)
        set_webhooks_before = telegram_api.set_webhook_count()

        patch_trigger(trigger, {"is_enabled": False})
        calls_before_online = len(telegram_api.endpoints)
        online = patch_trigger(trigger, {"is_enabled": True})

        assert online.status_code == status.HTTP_200_OK, online.content
        assert "telegram_registration_warning" not in online.json()
        assert "getWebhookInfo" in telegram_api.endpoints[calls_before_online:]
        assert set_webhooks_before == 1
        assert telegram_api.set_webhook_count() == 1

    def test_a_secret_rotated_in_the_request_that_goes_online_reaches_telegram(
        self, patch_trigger, acme, redis_client_mock, telegram_api
    ):
        trigger = _trigger(acme, "bot")
        _telegram_node_on(trigger)
        rotated_secret = _rotated_telegram_secret(trigger)
        patch_trigger(trigger, {"is_enabled": False})
        set_webhooks_before = telegram_api.set_webhook_count()

        online = patch_trigger(trigger, {"is_enabled": True, "auth_secret_id": rotated_secret.id})

        assert online.status_code == status.HTTP_200_OK, online.content
        assert "telegram_registration_warning" not in online.json()
        assert telegram_api.registered_secret_token == ROTATED_TELEGRAM_SECRET_TOKEN
        assert telegram_api.set_webhook_count() == set_webhooks_before + 1
        assert _telegram_registration_of(trigger) == (
            _callback_url(PUBLIC_BASE_URL, trigger),
            rotated_secret.id,
        )

    def test_a_telegram_failure_is_a_warning_and_the_trigger_stays_online(
        self, patch_trigger, acme, redis_client_mock, telegram_api
    ):
        trigger = _trigger(acme, "bot")
        node = _telegram_node_on(trigger)
        original_secret_id = WebhookTriggerAuth.objects.get(trigger=trigger).secret_id
        patch_trigger(trigger, {"is_enabled": False})
        patch_trigger(trigger, {"auth_secret_id": _rotated_telegram_secret(trigger).id})
        telegram_api.rejects_set_webhook = True

        online = patch_trigger(trigger, {"is_enabled": True})

        assert online.status_code == status.HTTP_200_OK, online.content
        assert online.json()["is_enabled"] is True
        assert online.json()["telegram_registration_warning"] == (
            "Switching it Online was saved, but re-registering it with Telegram failed for "
            f"one or more nodes and will need to be retried: node {node.pk}: Failed to "
            "register Telegram webhook: Telegram API rejected the request (error_code 400)"
        )
        trigger.refresh_from_db()
        assert trigger.is_enabled is True
        assert _telegram_registration_of(trigger)[1] == original_secret_id
        assert telegram_api.registered_secret_token == TELEGRAM_SECRET_TOKEN

    def test_going_offline_with_a_new_path_and_secret_calls_telegram_for_nothing(
        self, patch_trigger, acme, redis_client_mock, telegram_api
    ):
        trigger = _trigger(acme, "bot")
        _telegram_node_on(trigger)
        calls_before = list(telegram_api.endpoints)

        offline = patch_trigger(
            trigger,
            {
                "is_enabled": False,
                "path": "support-bot",
                "auth_secret_id": _rotated_telegram_secret(trigger).id,
            },
        )

        assert offline.status_code == status.HTTP_200_OK, offline.content
        assert "telegram_registration_warning" not in offline.json()
        assert telegram_api.endpoints == calls_before


def _published_channel_invalidations(redis_client_mock) -> list[str]:
    """Tokens of the channels whose cached config the realtime service was told to drop."""
    return [
        json.loads(call.args[1])["token"]
        for call in redis_client_mock.publish.call_args_list
        if call.args and call.args[0] == django_settings.REALTIME_CHANNELS_INVALIDATE_CHANNEL
    ]


@pytest.mark.django_db
class TestTwilioOnAnOfflineTrigger:
    """`/voice/` does not pass through the webhook service: the realtime service refuses
    the call itself when the channel's trigger is Offline, reading the switch from the
    channel lookup, whose cached copy it drops when the switch flips. Configuring the
    number still works while Offline, given a public address the trigger keeps."""

    @staticmethod
    def _twilio_channel_on(trigger: WebhookTrigger) -> RealtimeChannel:
        channel = RealtimeChannel.objects.create(name="phone line", org=trigger.org)
        TwilioChannel.objects.create(
            channel=channel,
            account_sid="AC" + "0" * 32,
            auth_token_secret=secret_service.create(
                text="twilio-auth-token",
                org=trigger.org,
                name=f"{trigger.path}-twilio-token-{channel.pk}",
            ),
            webhook_trigger=trigger,
        )
        return channel

    def _configure(self, client, channel: RealtimeChannel):
        with patch("tables.services.twilio_service._twilio_request") as twilio_request:
            response = client.post(
                reverse("twilio-configure-webhook"),
                {"phone_sid": "PN" + "0" * 32, "channel_token": str(channel.token)},
                format="json",
            )
        return response, twilio_request

    def test_an_offline_trigger_still_configures_the_servers_address(
        self, admin_client, acme, redis_client_mock
    ):
        channel = self._twilio_channel_on(_trigger(acme, "calls", is_enabled=False))

        response, twilio_request = self._configure(admin_client, channel)

        assert response.status_code == status.HTTP_200_OK, response.content
        assert twilio_request.call_args.kwargs["data"]["VoiceUrl"] == (
            f"{PUBLIC_BASE_URL}/voice/{channel.token}"
        )

    @pytest.mark.parametrize("is_enabled", [True, False], ids=["online", "offline"])
    def test_the_channel_lookup_carries_the_triggers_switch(
        self, api_client, acme, env_api_key, redis_client_mock, is_enabled
    ):
        channel = self._twilio_channel_on(_trigger(acme, "calls", is_enabled=is_enabled))
        raw_key, _key = env_api_key
        api_client.credentials(HTTP_X_API_KEY=raw_key)

        response = api_client.get(
            reverse("realtimechannel-lookup-by-token"), {"token": str(channel.token)}
        )

        assert response.status_code == status.HTTP_200_OK, response.content
        assert response.json()["twilio"]["webhook_trigger"]["is_enabled"] is is_enabled

    @pytest.mark.parametrize(
        ("is_enabled_before", "switched_to"),
        [(True, False), (False, True)],
        ids=["going-offline", "going-online"],
    )
    def test_switching_drops_the_cached_config_of_every_channel_on_the_trigger(
        self, patch_trigger, acme, redis_client_mock, is_enabled_before, switched_to
    ):
        trigger = _trigger(acme, "calls", is_enabled=is_enabled_before)
        channels = [self._twilio_channel_on(trigger) for _ in range(2)]
        channel_on_another_trigger = self._twilio_channel_on(_trigger(acme, "other"))
        redis_client_mock.publish.reset_mock()

        response = patch_trigger(trigger, {"is_enabled": switched_to})

        assert response.status_code == status.HTTP_200_OK, response.content
        assert sorted(_published_channel_invalidations(redis_client_mock)) == sorted(
            str(channel.token) for channel in channels
        )
        assert str(channel_on_another_trigger.token) not in (
            _published_channel_invalidations(redis_client_mock)
        )
