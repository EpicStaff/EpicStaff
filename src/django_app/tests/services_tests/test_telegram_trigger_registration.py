"""Telegram trigger registration and the inbound event fan-out.

(a) the trigger config sent to the webhook service seals the auth secret;
(b) `redis_pubsub.webhook_events_handler` fans one inbound event out to both the
    webhook and the Telegram handler, and one raising never stops the other;
(c) `register_telegram_trigger` sends `setWebhook` only when what EpicStaff last
    pushed is out of date or Telegram no longer holds it, and records what it pushed.
"""

import json
import uuid
from unittest.mock import patch

import pytest
from src.shared.models import GraphData, SessionData, trigger_config_id
import requests
from loguru import logger as loguru_logger

from tables.models.graph_models import Graph, TelegramTriggerNode, WebhookTriggerNode
from tables.models.python_models import PythonCode
from tables.models.session_models import Session
from tables.models.webhook_models import (
    WebhookTriggerAuthKind,
    WebhookTrigger,
)
from tables.services import redis_pubsub
from tables.services.converter_service import ConverterService
from tables.services.secrets import secret_service
from tables.services.session_manager_service import SessionManagerService
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.webhook_trigger_service import WebhookTriggerService

from tests.sealed_values import open_sealed


PUBLIC_BASE_URL = "https://staff.example.com"


@pytest.fixture(autouse=True)
def public_base_url(settings):
    """Telegram can call this server: it only calls a public https address."""
    settings.WEBHOOK_PUBLIC_BASE_URL = PUBLIC_BASE_URL


def _empty_session_data() -> SessionData:
    """Real session data with an empty graph: only the session's own records are under
    test, and a hand-made stand-in breaks as soon as production reads a new field."""
    return SessionData(id=1, org_id=1, audit_retention_days=0, graph=GraphData(name="stub", entrypoint="__end__", end_node=None))


def _stub_publish(monkeypatch):
    sm = SessionManagerService()
    monkeypatch.setattr(
        sm, "create_session_data", lambda session, **kwargs: _empty_session_data()
    )
    monkeypatch.setattr(
        sm.redis_service, "publish_session_data", lambda session_data, **kwargs: 2
    )
    return sm


class _FakeRedis:
    def pubsub(self):
        return object()

    def keys(self, pattern):
        return []


@pytest.fixture
def no_registration_side_effects(monkeypatch):
    """Saving a TelegramTriggerNode fires a signal that publishes the webhook configs
    to Redis and calls Telegram's setWebhook; these tests are about the converter and
    the event fan-out, not that signal (see TestTelegramNodeAttachRepublishesConfigs
    below)."""
    monkeypatch.setattr(WebhookTriggerService, "register_webhooks", lambda self: True)
    monkeypatch.setattr(
        TelegramTriggerService,
        "register_telegram_trigger",
        lambda self, telegram_trigger_instance=None, **kwargs: None,
    )


def _trigger_with_nodes(org, path, node_kinds) -> tuple[WebhookTrigger, Graph]:
    trigger = WebhookTrigger.objects.create(path=path, org=org)
    graph = Graph.objects.create(name=f"g-{path}", org=org)
    if "webhook" in node_kinds:
        WebhookTriggerNode.objects.create(
            node_name=f"{path}-webhook-node", graph=graph, webhook_trigger=trigger,
            python_code=PythonCode.objects.create(code="def handler(event, context): return event", entrypoint="handler"),
        )
    if "telegram" in node_kinds:
        TelegramTriggerNode.objects.create(node_name=f"{path}-telegram-node", graph=graph, webhook_trigger=trigger)
    return trigger, graph


WEBHOOK_AUTH_PLAINTEXT = "webhook-auth-secret-" + "w" * 20


@pytest.mark.django_db
@pytest.mark.usefixtures("no_registration_side_effects")
def test_config_conversion_seals_the_trigger_auth_secret(default_org):
    trigger, _ = _trigger_with_nodes(default_org, "sealed-path", ())
    WebhookTriggerService().set_trigger_auth_secret(
        trigger,
        secret=secret_service.create(
            text=WEBHOOK_AUTH_PLAINTEXT, org=default_org, name="sealed-path-auth"
        ),
        kind=WebhookTriggerAuthKind.WEBHOOK,
    )

    trigger.refresh_from_db()

    pydantic_config = ConverterService().convert_webhook_trigger_to_pydantic(trigger)

    assert pydantic_config.auth.secret != WEBHOOK_AUTH_PLAINTEXT
    assert open_sealed(pydantic_config.auth.secret) == WEBHOOK_AUTH_PLAINTEXT


@pytest.fixture
def pubsub(monkeypatch):
    monkeypatch.setattr(redis_pubsub.RedisPubSub, "_create_redis_client", lambda self: _FakeRedis())
    monkeypatch.setattr(redis_pubsub, "close_old_connections", lambda: None)
    service = redis_pubsub.RedisPubSub()
    monkeypatch.setattr(service, "_save_session_storage_files", lambda session: None)
    _stub_publish(monkeypatch)
    return service


@pytest.mark.django_db
@pytest.mark.usefixtures("no_registration_side_effects")
@pytest.mark.parametrize(
    ("node_kinds", "webhook_branch_raises", "sessions"),
    [
        # One event fans out to every node type attached to the path: no exclusivity.
        (("webhook", "telegram"), False, 2),
        # One branch failing never stops the other.
        (("webhook", "telegram"), True, 1),
    ],
    ids=["both-nodes", "webhook-branch-raises"],
)
def test_inbound_event_starts_a_session_per_attached_node(
    default_org, pubsub, monkeypatch, node_kinds, webhook_branch_raises, sessions
):
    trigger, graph = _trigger_with_nodes(default_org, "e2e-path", node_kinds)
    if webhook_branch_raises:
        monkeypatch.setattr(
            WebhookTriggerService, "handle_webhook_trigger",
            lambda self, *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
        )

    pubsub.webhook_events_handler({
        "data": json.dumps({
            # Telegram's registered setWebhook URL ends in a slash; the handler normalizes it.
            "path": f"{trigger.path}/",
            "payload": {"message": {"text": "hi"}},
            "config_id": trigger_config_id(trigger.org_id, trigger.path),
        })
    })

    assert Session.objects.filter(graph=graph).count() == sessions


BOT_TOKEN = "123456789:AAH-live-check-SECRET-bot-token"
INVALID_SECRET_TOKEN = "has spaces and SECRET-value!"


def _apply_blocker(node, blocker_code, settings):
    """Put an already-registered node into the state named by `blocker_code`, in memory only.

    Unsaved on purpose: saving the node would fire the registration signal.
    """
    from tables.models import Secret
    from tables.services.secrets import secret_encryption

    webhook_trigger = node.webhook_trigger
    auth = webhook_trigger.auth
    if blocker_code == "no_bot_key":
        node.telegram_bot_api_key_secret = None
    elif blocker_code == "no_webhook_trigger":
        node.webhook_trigger = None
    elif blocker_code == "public_url_not_https":
        settings.WEBHOOK_PUBLIC_BASE_URL = "http://localhost"
    elif blocker_code == "auth_kind_conflict":
        auth.kind = WebhookTriggerAuthKind.WEBHOOK
    elif blocker_code == "no_telegram_secret":
        auth.secret = None
    elif blocker_code == "invalid_telegram_secret":
        secret = Secret.objects.get(pk=auth.secret_id)
        secret_encryption.encrypt(text=INVALID_SECRET_TOKEN).write_to(secret)
        secret.save()
    else:
        raise ValueError(blocker_code)


def _telegram_response(url, *, status_code=200, body=None):
    """A real `requests.Response`, so `raise_for_status()` and `.json()` behave as in production."""
    response = requests.models.Response()
    response.status_code = status_code
    response.url = url
    response._content = json.dumps(body if body is not None else {}).encode()
    return response


class _FakeTelegramApi:
    """Stands in for Telegram's HTTP API and records every endpoint hit, in order.

    `webhook_info` drives `getWebhookInfo`: the registered URL string, or a
    callable `(url) -> Response` that may raise, to simulate a failure.
    """

    def __init__(self):
        self.endpoints = []
        self.set_webhook_requests = []
        self.webhook_info = ""

    def __call__(self, method, url, params=None, **kwargs):
        endpoint = url.rsplit("/", 1)[-1]
        self.endpoints.append(endpoint)
        if endpoint == "setWebhook":
            self.set_webhook_requests.append((url, params))
        if endpoint == "getWebhookInfo":
            if callable(self.webhook_info):
                return self.webhook_info(url)
            return _telegram_response(
                url,
                body={
                    "ok": True,
                    "result": {"url": self.webhook_info, "pending_update_count": 0},
                },
            )
        return _telegram_response(url, body={"ok": True, "result": True})


@pytest.mark.django_db
class TestRegistrationConfirmsWebhookWithTelegram:
    """The stored `registered_*` columns record what EpicStaff last pushed, not
    what Telegram holds now: a webhook deleted outside EpicStaff must be
    re-registered on the next save, while one held by another node sharing the
    bot key is left alone unless forced. Only Telegram's HTTP layer is faked;
    the service and DB run for real."""

    PATH = "live-check-path"
    # Fixed so the expected URL is known before the trigger exists.
    PUBLIC_ID = uuid.UUID("6b1f0c2d3e4a4b5c8d9e0f1a2b3c4d5e")
    SECRET_TOKEN = "LiveCheckSecret123-xxxxxxxxxxxxx"

    @pytest.fixture
    def expected_url(self):
        return f"{PUBLIC_BASE_URL}/webhooks/{self.PUBLIC_ID.hex}/{self.PATH}/"

    @pytest.fixture(autouse=True)
    def _stub_register_webhooks(self, monkeypatch):
        monkeypatch.setattr(WebhookTriggerService, "register_webhooks", lambda self: True)

    @pytest.fixture
    def service(self):
        from types import SimpleNamespace

        from utils.singleton_meta import SingletonMeta

        previous = SingletonMeta._instances.pop(TelegramTriggerService, None)
        yield TelegramTriggerService(
            session_manager_service=SimpleNamespace(),
            webhook_trigger_service=SimpleNamespace(),
        )
        SingletonMeta._instances.pop(TelegramTriggerService, None)
        if previous is not None:
            SingletonMeta._instances[TelegramTriggerService] = previous

    @pytest.fixture
    def telegram_api(self, monkeypatch):
        fake_api = _FakeTelegramApi()
        monkeypatch.setattr("tables.services.telegram_trigger_service.requests.request", fake_api)
        monkeypatch.setattr("tables.services.telegram_trigger_service.time.sleep", lambda _: None)
        return fake_api

    @pytest.fixture
    def captured_logs(self):
        messages = []
        sink_id = loguru_logger.add(lambda message: messages.append(str(message)), level="DEBUG")
        yield messages
        loguru_logger.remove(sink_id)

    @pytest.fixture
    def registered_node(self, default_org, service, telegram_api, expected_url):
        """A node whose first registration went through, so the stored record matches."""
        graph = Graph.objects.create(name=f"g-{self.PATH}", org=default_org)
        trigger = WebhookTrigger.objects.create(
            path=self.PATH,
            org=default_org,
            public_id=self.PUBLIC_ID,
        )
        WebhookTriggerService().set_trigger_auth_secret(
            trigger,
            secret=secret_service.create(
                text=self.SECRET_TOKEN, org=default_org, name=f"{self.PATH}-tg-secret"
            ),
            kind=WebhookTriggerAuthKind.TELEGRAM,
        )
        with patch.object(
            TelegramTriggerService,
            "register_telegram_trigger",
            lambda self, telegram_trigger_instance=None, **kwargs: None,
        ):
            node = TelegramTriggerNode.objects.create(
                node_name=f"node-{self.PATH}",
                graph=graph,
                webhook_trigger=trigger,
                telegram_bot_api_key_secret=secret_service.create(
                    text=BOT_TOKEN, org=default_org, name=f"{self.PATH}-bot-secret"
                ),
            )
        service.register_telegram_trigger(telegram_trigger_instance=node)
        node.refresh_from_db()
        assert node.webhook_trigger.auth.registered_webhook_url == expected_url
        telegram_api.endpoints.clear()
        return node

    def test_registration_sends_the_callback_url_and_the_user_secret_token(
        self, registered_node, telegram_api, expected_url
    ):
        assert telegram_api.set_webhook_requests == [
            (
                f"https://api.telegram.org/bot{BOT_TOKEN}/setWebhook",
                {"url": expected_url, "secret_token": self.SECRET_TOKEN},
            )
        ]
        # The webhook service checks inbound Telegram calls against this header.
        assert registered_node.webhook_trigger.auth.header_name == "X-Telegram-Bot-Api-Secret-Token"

    def test_rotating_the_trigger_secret_registers_the_new_token(
        self, default_org, registered_node, service, telegram_api, expected_url
    ):
        rotated_token = "LiveCheckRotated456-xxxxxxxxxxxx"
        telegram_api.webhook_info = expected_url
        WebhookTriggerService().set_trigger_auth_secret(
            registered_node.webhook_trigger,
            secret=secret_service.create(
                text=rotated_token, org=default_org, name=f"{self.PATH}-tg-secret-rotated"
            ),
            kind=WebhookTriggerAuthKind.TELEGRAM,
        )
        registered_node.refresh_from_db()

        service.register_telegram_trigger(telegram_trigger_instance=registered_node)

        assert telegram_api.endpoints == ["setWebhook"]
        assert telegram_api.set_webhook_requests[-1][1]["secret_token"] == rotated_token

    def test_first_registration_sends_setwebhook_without_querying_webhook_info(
        self, registered_node, service, telegram_api
    ):
        auth = registered_node.webhook_trigger.auth
        auth.registered_webhook_url = None
        auth.save(update_fields=["registered_webhook_url"])

        service.register_telegram_trigger(telegram_trigger_instance=registered_node)

        assert telegram_api.endpoints == ["setWebhook"]

    @pytest.mark.parametrize("strip_trailing_slash", [False, True])
    def test_resync_skipped_when_telegram_confirms_the_url(
        self, registered_node, service, telegram_api, expected_url, strip_trailing_slash
    ):
        telegram_api.webhook_info = (
            expected_url.rstrip("/") if strip_trailing_slash else expected_url
        )

        result = service.register_telegram_trigger(telegram_trigger_instance=registered_node)

        assert result is None
        assert telegram_api.endpoints == ["getWebhookInfo"]

    def test_resync_re_registers_when_webhook_was_deleted_outside_epicstaff(
        self, registered_node, service, telegram_api, captured_logs
    ):
        telegram_api.webhook_info = ""

        result = service.register_telegram_trigger(telegram_trigger_instance=registered_node)

        assert result == {"ok": True, "result": True}
        assert telegram_api.endpoints == ["getWebhookInfo", "setWebhook"]
        assert not any(BOT_TOKEN in message for message in captured_logs)

    def test_resync_keeps_a_webhook_another_node_holds_for_the_bot_key(
        self, registered_node, service, telegram_api, captured_logs
    ):
        telegram_api.webhook_info = f"{PUBLIC_BASE_URL}/webhooks/other-node-path/"

        result = service.register_telegram_trigger(telegram_trigger_instance=registered_node)

        assert result is None
        assert telegram_api.endpoints == ["getWebhookInfo"]
        assert not any(BOT_TOKEN in message for message in captured_logs)

    @pytest.mark.parametrize(
        "held_by", ["another-node", "this-node"], ids=["another-node", "this-node"]
    )
    def test_force_sends_setwebhook_without_querying_webhook_info(
        self, registered_node, service, telegram_api, expected_url, held_by
    ):
        telegram_api.webhook_info = (
            f"{PUBLIC_BASE_URL}/webhooks/other-node-path/" if held_by == "another-node" else expected_url
        )

        result = service.register_telegram_trigger(
            telegram_trigger_instance=registered_node, force=True
        )

        assert result == {"ok": True, "result": True}
        assert telegram_api.endpoints == ["setWebhook"]

    # http_401 is a rejected bot key: the save path keeps the skip for it too.
    @pytest.mark.parametrize(
        "failure", ["connection_error", "http_502", "http_401", "ok_false"]
    )
    def test_resync_keeps_the_skip_when_webhook_info_is_unavailable(
        self, registered_node, service, telegram_api, captured_logs, failure, expected_url
    ):
        def _fail(url):
            if failure == "connection_error":
                raise requests.exceptions.ConnectionError(f"Max retries exceeded with url: {url}")
            if failure == "http_502":
                return _telegram_response(url, status_code=502, body={"ok": False})
            if failure == "http_401":
                return _telegram_response(url, status_code=401, body={"ok": False})
            return _telegram_response(url, body={"ok": False, "description": f"bad {url}"})

        telegram_api.webhook_info = _fail

        result = service.register_telegram_trigger(telegram_trigger_instance=registered_node)

        assert result is None
        # One getWebhookInfo attempt, and no setWebhook that would only retry into the same outage.
        assert telegram_api.endpoints == ["getWebhookInfo"]
        assert not any(BOT_TOKEN in message for message in captured_logs)
        registered_node.webhook_trigger.auth.refresh_from_db()
        assert registered_node.webhook_trigger.auth.registered_webhook_url == expected_url

    def test_unresolvable_bot_key_raises_before_any_telegram_call_even_when_forced(
        self, registered_node, service, telegram_api
    ):
        from tables.models import Secret
        from tables.services.secrets.exceptions import SecretResolutionError

        Secret.objects.filter(pk=registered_node.telegram_bot_api_key_secret_id).update(
            value="not-a-fernet-token"
        )

        with pytest.raises(SecretResolutionError):
            service.register_telegram_trigger(telegram_trigger_instance=registered_node, force=True)

        assert telegram_api.endpoints == []

    def test_failed_single_attempt_setwebhook_is_sent_once_and_records_nothing(
        self, registered_node, service, telegram_api
    ):
        from tables.exceptions import RegisterTelegramTriggerError

        auth = registered_node.webhook_trigger.auth
        auth.registered_webhook_url = None
        auth.save(update_fields=["registered_webhook_url"])

        def _set_webhook_unreachable(method, url, **kwargs):
            telegram_api.endpoints.append(url.rsplit("/", 1)[-1])
            raise requests.exceptions.ConnectionError(f"Max retries exceeded with url: {url}")

        with patch(
            "tables.services.telegram_trigger_service.requests.request", _set_webhook_unreachable
        ):
            with pytest.raises(RegisterTelegramTriggerError):
                service.register_telegram_trigger(
                    telegram_trigger_instance=registered_node,
                    force=True,
                    single_attempt=True,
                )

        assert telegram_api.endpoints == ["setWebhook"]
        auth.refresh_from_db()
        assert auth.registered_webhook_url is None

    @pytest.mark.parametrize("blocker_code", ["no_bot_key", "no_webhook_trigger"])
    def test_half_configured_node_is_skipped_quietly_before_any_call(
        self, registered_node, service, telegram_api, settings, blocker_code
    ):
        _apply_blocker(registered_node, blocker_code, settings)

        result = service.register_telegram_trigger(telegram_trigger_instance=registered_node)

        assert result is None
        assert telegram_api.endpoints == []

    @pytest.mark.parametrize(
        "blocker_code",
        ["public_url_not_https", "auth_kind_conflict", "no_telegram_secret", "invalid_telegram_secret"],
    )
    def test_misconfigured_node_raises_the_same_error_before_any_call(
        self,
        registered_node,
        service,
        telegram_api,
        settings,
        blocker_code,
    ):
        from tables.exceptions import TelegramRegistrationPreconditionError

        _apply_blocker(registered_node, blocker_code, settings)

        with pytest.raises(TelegramRegistrationPreconditionError) as exc_info:
            service.register_telegram_trigger(telegram_trigger_instance=registered_node)

        assert exc_info.value.status_code == 400
        assert INVALID_SECRET_TOKEN not in str(exc_info.value.detail)
        assert telegram_api.endpoints == []
