"""
Prefix-based exclusivity routing for webhook/telegram triggers has
been removed in favor of DB-driven fan-out. `WebhookTrigger`s no longer carry
a `telegram-trigger/`-prefixed tunnel-registration name -- both
`WebhookTriggerNode` and `TelegramTriggerNode` register and resolve under the
same bare `WebhookTrigger.path`, and a single `WebhookTrigger` may legitimately
be attached to both node types at once (zero, one, or both fan out).

This suite proves:

(a) the tunnel name registered by the converter is always the bare path,
    regardless of which trigger node type(s) are attached;
(b) `redis_pubsub.webhook_events_handler` fans a single inbound event out to
    both `WebhookTriggerService` and `TelegramTriggerService` independently --
    a trigger attached to both node types starts sessions for both, and one
    handler raising an exception never prevents the other from running.
"""

import json
import uuid
from unittest.mock import patch

import pytest
from src.shared.models import GraphData, SessionData
import requests
from loguru import logger as loguru_logger

from tables.models.graph_models import Graph, TelegramTriggerNode, WebhookTriggerNode
from tables.models.python_models import PythonCode
from tables.models.session_models import Session
from tables.models.webhook_models import (
    DirectWebhookConfig,
    NgrokWebhookConfig,
    ProviderType,
    WebhookTriggerAuth,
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
    """Saving a TelegramTriggerNode fires a signal that pushes the tunnel
    registration to Redis and calls Telegram's setWebhook; these tests are about
    the converter and the event fan-out, not that signal (see
    TestTelegramNodeAttachResyncsTunnelRegistration below)."""
    monkeypatch.setattr(WebhookTriggerService, "register_webhooks", lambda self: True)
    monkeypatch.setattr(
        TelegramTriggerService,
        "register_telegram_trigger",
        lambda self, telegram_trigger_instance=None, **kwargs: None,
    )


def _trigger_with_nodes(org, path, provider, node_kinds) -> tuple[WebhookTrigger, Graph]:
    trigger = WebhookTrigger.objects.create(path=path, provider_type=provider, org=org)
    graph = Graph.objects.create(name=f"g-{path}", org=org)
    if "webhook" in node_kinds:
        WebhookTriggerNode.objects.create(
            node_name=f"{path}-webhook-node", graph=graph, webhook_trigger=trigger,
            python_code=PythonCode.objects.create(code="def handler(event, context): return event", entrypoint="handler"),
        )
    if "telegram" in node_kinds:
        TelegramTriggerNode.objects.create(node_name=f"{path}-telegram-node", graph=graph, webhook_trigger=trigger)
    return trigger, graph


def _ngrok_config(org, trigger) -> NgrokWebhookConfig:
    return NgrokWebhookConfig.objects.create(
        name=f"cfg-{trigger.path}",
        auth_token_secret=secret_service.create(text="tok", org=org, name=f"cfg-{trigger.path}-secret"),
        trigger=trigger,
    )


NODE_KINDS = pytest.mark.parametrize(
    "node_kinds",
    [(), ("webhook",), ("telegram",), ("webhook", "telegram")],
    ids=["no-node", "webhook-node", "telegram-node", "both-nodes"],
)


@pytest.mark.django_db
@pytest.mark.usefixtures("no_registration_side_effects")
@NODE_KINDS
@pytest.mark.parametrize("provider", [ProviderType.NGROK, ProviderType.DIRECT])
def test_tunnel_is_registered_under_the_path_and_organization_key_whatever_nodes_are_attached(
    default_org, node_kinds, provider
):
    trigger, _ = _trigger_with_nodes(default_org, "tg-path", provider, node_kinds)
    converter = ConverterService()
    if provider == ProviderType.NGROK:
        config = _ngrok_config(default_org, trigger)
        pydantic_config = converter.convert_ngrok_webhook_config_to_pydantic(config)
    else:
        config = DirectWebhookConfig.objects.create(trigger=trigger)
        pydantic_config = converter.convert_direct_webhook_config_to_pydantic(config)

    assert (
        pydantic_config.name,
        pydantic_config.org_id,
        pydantic_config.public_id,
        pydantic_config.legacy_path_route,
    ) == (trigger.path, trigger.org_id, trigger.public_id.hex, False)
    assert pydantic_config.unique_id == f"{provider}:{trigger.org_id}:{trigger.path}" == config.get_redis_key()


WEBHOOK_AUTH_PLAINTEXT = "webhook-auth-secret-" + "w" * 20


@pytest.mark.django_db
@pytest.mark.usefixtures("no_registration_side_effects")
def test_ngrok_config_conversion_seals_the_auth_token_and_the_trigger_auth_secret(default_org):
    trigger, _ = _trigger_with_nodes(default_org, "sealed-path", ProviderType.NGROK, ())
    config = _ngrok_config(default_org, trigger)
    WebhookTriggerService().set_trigger_auth_secret(
        trigger,
        secret=secret_service.create(
            text=WEBHOOK_AUTH_PLAINTEXT, org=default_org, name="sealed-path-auth"
        ),
        kind=WebhookTriggerAuthKind.WEBHOOK,
    )

    pydantic_config = ConverterService().convert_ngrok_webhook_config_to_pydantic(config)

    assert pydantic_config.auth_token != "tok"
    assert open_sealed(pydantic_config.auth_token) == "tok"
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
        (("webhook",), False, 1),
        (("telegram",), False, 1),
        # One event fans out to every node type attached to the path: no exclusivity.
        (("webhook", "telegram"), False, 2),
        # One branch failing never stops the other.
        (("telegram",), True, 1),
    ],
    ids=["webhook-node", "telegram-node", "both-nodes", "webhook-branch-raises"],
)
def test_inbound_event_starts_a_session_per_attached_node(
    default_org, pubsub, monkeypatch, node_kinds, webhook_branch_raises, sessions
):
    trigger, graph = _trigger_with_nodes(default_org, "e2e-path", ProviderType.NGROK, node_kinds)
    _ngrok_config(default_org, trigger)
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
            "config_id": f"ngrok:{trigger.org_id}:{trigger.path}",
        })
    })

    assert Session.objects.filter(graph=graph).count() == sessions


@pytest.mark.django_db
class TestTelegramNodeAttachResyncsTunnelRegistration:
    """Code-review-flagged gap: the realistic ordering is
    `WebhookTrigger` + `NgrokWebhookConfig`/`DirectWebhookConfig` created
    FIRST (the only way to obtain one is via `OrgScopedPrimaryKeyRelatedField
    (queryset=WebhookTrigger.objects.all())` on `TelegramTriggerNodeSerializer`
    -- it picks an EXISTING trigger, it never creates one), registered under
    the bare path since no Telegram node exists yet. Attaching a
    `TelegramTriggerNode` to that trigger afterward must still re-push the
    tunnel registration via `tables.signals.telegram_signals` so
    `register_telegram_trigger`'s tunnel-URL read never races a stale
    (pre-attach) tunnel connection."""

    def test_attaching_telegram_node_triggers_register_webhooks(
        self, default_org, monkeypatch
    ):
        from tables.signals import telegram_signals

        trigger = WebhookTrigger.objects.create(
            path="attach-resync-path",
            provider_type=ProviderType.NGROK,
            org=default_org,
        )
        NgrokWebhookConfig.objects.create(
            name="cfg-attach",
            auth_token_secret=secret_service.create(
                text="tok", org=default_org, name="cfg-attach-secret"
            ),
            trigger=trigger,
        )

        calls = []
        monkeypatch.setattr(
            WebhookTriggerService,
            "register_webhooks",
            lambda self: calls.append("register_webhooks") or True,
        )
        monkeypatch.setattr(
            TelegramTriggerService,
            "register_telegram_trigger",
            lambda self, telegram_trigger_instance: calls.append(
                "register_telegram_trigger"
            ),
        )

        graph = Graph.objects.create(name="g-attach-resync", org=default_org)
        TelegramTriggerNode.objects.create(
            node_name="attach-resync-node", graph=graph, webhook_trigger=trigger
        )

        # Tunnel resync must happen, and BEFORE telling Telegram to
        # setWebhook -- the outbound registration must reflect the new
        # (prefixed) name before we ask Telegram to call it / before we try
        # to read its (now possibly-stale) tunnel URL.
        assert calls == ["register_webhooks", "register_telegram_trigger"]

    def test_deleting_telegram_node_resyncs_tunnel_registration(
        self, default_org, monkeypatch
    ):
        trigger = WebhookTrigger.objects.create(
            path="detach-resync-path",
            provider_type=ProviderType.NGROK,
            org=default_org,
        )
        NgrokWebhookConfig.objects.create(
            name="cfg-detach",
            auth_token_secret=secret_service.create(
                text="tok", org=default_org, name="cfg-detach-secret"
            ),
            trigger=trigger,
        )
        graph = Graph.objects.create(name="g-detach-resync", org=default_org)
        node = TelegramTriggerNode.objects.create(
            node_name="detach-resync-node", graph=graph, webhook_trigger=trigger
        )

        calls = []
        monkeypatch.setattr(
            WebhookTriggerService,
            "register_webhooks",
            lambda self: calls.append("register_webhooks") or True,
        )

        node.delete()

        assert calls == ["register_webhooks"]


@pytest.mark.django_db
class TestUserProvidedTelegramSecretRegistration:
    """The Telegram secret is user-provided (via `WebhookTriggerService.
    set_trigger_auth_secret`, same as the webhook-trigger strategy) --
    EpicStaff no longer auto-generates one. `register_telegram_trigger`
    reads it from `WebhookTriggerAuth(kind=telegram).secret` and fails
    loudly if it isn't set yet, rather than inventing one."""

    @pytest.fixture(autouse=True)
    def _stub_register_webhooks(self, monkeypatch):
        """`_make_node()`'s `WebhookTrigger`/`NgrokWebhookConfig`/node saves
        fire unrelated signals that call `register_webhooks()` -- keep that
        a no-op so tests don't need a live Redis. Deliberately does NOT
        touch `TelegramTriggerService.register_telegram_trigger` at the
        class level: patching that here would also shadow the explicit
        `service.register_telegram_trigger(...)` call each test makes on
        its own `fresh_service` instance below (a plain function assigned to
        a class shadows ALL instances' bound-method lookups, not just the
        one used during setup) -- see `_make_node`'s narrowly-scoped
        `patch.object` instead.
        """
        monkeypatch.setattr(
            WebhookTriggerService, "register_webhooks", lambda self: True
        )

    @pytest.fixture
    def fresh_service(self, monkeypatch):
        """A `TelegramTriggerService` built with stub dependencies, bypassing
        the cached `SingletonMeta` instance so this test's stubs don't leak
        into (or get clobbered by) other tests."""
        from types import SimpleNamespace

        from utils.singleton_meta import SingletonMeta

        previous = SingletonMeta._instances.get(TelegramTriggerService)

        def _build(*, tunnel_url="https://tunnel.test", register_webhooks_calls=None):
            SingletonMeta._instances.pop(TelegramTriggerService, None)
            calls = (
                register_webhooks_calls if register_webhooks_calls is not None else []
            )
            service = TelegramTriggerService(
                session_manager_service=SimpleNamespace(),
                webhook_trigger_service=SimpleNamespace(
                    wait_for_tunnel_url_for_trigger=lambda trigger: tunnel_url,
                    register_webhooks=lambda: calls.append("register_webhooks") or True,
                ),
            )
            return service, calls

        yield _build

        if previous is None:
            SingletonMeta._instances.pop(TelegramTriggerService, None)
        else:
            SingletonMeta._instances[TelegramTriggerService] = previous

    def _make_node(
        self,
        *,
        default_org,
        path,
        telegram_secret_token=None,
    ):
        graph = Graph.objects.create(name=f"g-{path}", org=default_org)
        trigger = WebhookTrigger.objects.create(
            path=path, provider_type=ProviderType.NGROK, org=default_org
        )
        NgrokWebhookConfig.objects.create(
            name=f"cfg-{path}",
            auth_token_secret=secret_service.create(
                text="tok", org=default_org, name=f"{path}-ngrok-secret"
            ),
            trigger=trigger,
        )
        if telegram_secret_token is not None:
            self._set_secret(default_org, trigger, telegram_secret_token)
        # Scoped to just this call -- a class-level patch here would also
        # shadow the explicit `service.register_telegram_trigger(...)` call
        # each test makes afterward on its own `fresh_service` instance,
        # since a plain function assigned to a class shadows every
        # instance's bound-method lookup, not just this one.
        with patch.object(
            TelegramTriggerService,
            "register_telegram_trigger",
            lambda self, telegram_trigger_instance=None, **kwargs: None,
        ):
            return TelegramTriggerNode.objects.create(
                node_name=f"node-{path}",
                graph=graph,
                webhook_trigger=trigger,
                telegram_bot_api_key_secret=secret_service.create(
                    text="bot-token-abc", org=default_org, name=f"{path}-bot-secret"
                ),
            )

    def _set_secret(self, org, trigger, token, name_suffix=""):
        secret = secret_service.create(
            text=token, org=org, name=f"tg-secret-{trigger.path}{name_suffix}"
        )
        return WebhookTriggerService().set_trigger_auth_secret(
            trigger, secret=secret, kind=WebhookTriggerAuthKind.TELEGRAM
        )

    def test_registration_fails_when_no_secret_configured(
        self, default_org, fresh_service
    ):
        from tables.exceptions import RegisterTelegramTriggerError

        node = self._make_node(default_org=default_org, path="no-secret-configured")
        service, _ = fresh_service()

        with pytest.raises(RegisterTelegramTriggerError):
            service.register_telegram_trigger(telegram_trigger_instance=node)

    def test_setwebhook_receives_the_user_provided_secret_token(
        self, default_org, fresh_service, monkeypatch
    ):
        node = self._make_node(
            default_org=default_org,
            path="user-secret-1",
            telegram_secret_token="UserSecretA123-xxxxxxxxxxxxxxxxx",
        )
        service, _calls = fresh_service()

        seen = {}
        monkeypatch.setattr(
            service,
            "_call_telegram_api",
            lambda method, api_key, endpoint, params=None, single_attempt=False: seen.update(params=params)
            or {"ok": True},
        )

        service.register_telegram_trigger(telegram_trigger_instance=node)

        assert seen["params"]["secret_token"] == "UserSecretA123-xxxxxxxxxxxxxxxxx"
        # (The `WebhookTriggerAuth` post_save push-to-`webhook` is exercised
        # separately, at the signal layer, in `test_webhook_trigger_node_
        # attach_resync.py`-style coverage -- it fires against the real
        # singleton `WebhookTriggerService()`, a different object than this
        # test's stubbed `service.webhook_trigger_service`.)

        node.refresh_from_db()
        auth = node.webhook_trigger.auth
        assert auth.kind == WebhookTriggerAuthKind.TELEGRAM
        assert auth.header_name == "X-Telegram-Bot-Api-Secret-Token"

    def test_setwebhook_receives_the_tunnel_callback_url_for_the_trigger_path(
        self, default_org, fresh_service, monkeypatch
    ):
        node = self._make_node(
            default_org=default_org,
            path="callback-url-format",
            telegram_secret_token="UserSecretURL123-xxxxxxxxxxxxxxx",
        )
        service, _calls = fresh_service(tunnel_url="https://tunnel.test")
        seen = {}
        monkeypatch.setattr(
            service,
            "_call_telegram_api",
            lambda method, api_key, endpoint, params=None, single_attempt=False: seen.update(
                endpoint=endpoint, params=params
            )
            or {"ok": True},
        )

        service.register_telegram_trigger(telegram_trigger_instance=node)

        assert seen["endpoint"] == "setWebhook"
        expected_url = (
            f"https://tunnel.test/webhooks/{node.webhook_trigger.public_id.hex}/callback-url-format/"
        )
        assert seen["params"]["url"] == expected_url
        node.refresh_from_db()
        assert node.webhook_trigger.auth.registered_webhook_url == expected_url

    def test_setwebhook_still_retries_connection_errors_three_times(
        self, default_org, fresh_service, monkeypatch
    ):
        """`getWebhookInfo` uses a single attempt; registration must keep its retries."""
        import requests

        from tables.exceptions import RegisterTelegramTriggerError

        node = self._make_node(
            default_org=default_org,
            path="setwebhook-retries",
            telegram_secret_token="UserSecretRetry123-xxxxxxxxxxxxx",
        )
        service, _calls = fresh_service()
        attempts = []

        def _unreachable(method, url, **kwargs):
            attempts.append(url)
            raise requests.exceptions.ConnectionError("unreachable")

        monkeypatch.setattr(
            "tables.services.telegram_trigger_service.requests.request", _unreachable
        )
        monkeypatch.setattr("tables.services.telegram_trigger_service.time.sleep", lambda _: None)

        with pytest.raises(RegisterTelegramTriggerError):
            service.register_telegram_trigger(telegram_trigger_instance=node)

        assert len(attempts) == 3

    def test_resync_fires_when_the_user_changes_the_secret_via_the_api(
        self, default_org, fresh_service, monkeypatch
    ):
        """The core reversed-decision guarantee: editing the trigger's secret
        (as a user would, via `set_trigger_auth_secret`) must re-push to
        Telegram, even though nothing about the node/URL/bot-key changed."""
        node = self._make_node(
            default_org=default_org,
            path="user-secret-rotate",
            telegram_secret_token="SecretAAA111-xxxxxxxxxxxxxxxxxxx",
        )
        service, _ = fresh_service()
        pushed_tokens = []
        monkeypatch.setattr(
            service,
            "_call_telegram_api",
            lambda method, api_key, endpoint, params=None, single_attempt=False: pushed_tokens.append(
                params["secret_token"]
            )
            or {"ok": True},
        )

        service.register_telegram_trigger(telegram_trigger_instance=node)
        assert pushed_tokens == ["SecretAAA111-xxxxxxxxxxxxxxxxxxx"]

        # User changes the secret via the trigger API (same code path as
        # WebhookTriggerViewSet's auth_secret_id).
        node.refresh_from_db()
        self._set_secret(
            default_org,
            node.webhook_trigger,
            "SecretBBB222-xxxxxxxxxxxxxxxxxxx",
            name_suffix="-b",
        )

        service.register_telegram_trigger(telegram_trigger_instance=node)

        assert pushed_tokens == [
            "SecretAAA111-xxxxxxxxxxxxxxxxxxx",
            "SecretBBB222-xxxxxxxxxxxxxxxxxxx",
        ]

    def test_conflicting_kind_is_rejected(self, default_org, fresh_service):
        """`register_telegram_trigger`'s own kind guard is exercised here via
        a `WebhookTriggerAuth` row created directly through the ORM --
        `WebhookTriggerService.set_trigger_auth_secret` (the API-facing path)
        now refuses to set `kind=webhook` on a trigger already driving a
        `TelegramTriggerNode` in the first place, so this
        conflicting state can no longer be reached through that service
        method; it's still reachable via a direct write, e.g. a stale row
        from before a node was attached."""
        from tables.exceptions import RegisterTelegramTriggerError

        node = self._make_node(default_org=default_org, path="conflicting-kind")
        WebhookTriggerAuth.objects.create(
            trigger=node.webhook_trigger,
            kind=WebhookTriggerAuthKind.WEBHOOK,
            secret=secret_service.create(
                text="epicstaff-key-1", org=default_org, name="conflict-webhook-secret"
            ),
        )
        service, _ = fresh_service()

        with pytest.raises(RegisterTelegramTriggerError):
            service.register_telegram_trigger(telegram_trigger_instance=node)

    def test_setting_a_secret_with_disallowed_characters_is_rejected(self, default_org):
        trigger = WebhookTrigger.objects.create(
            path="bad-charset-path", provider_type=ProviderType.NGROK, org=default_org
        )
        bad_secret = secret_service.create(
            text="has spaces!", org=default_org, name="bad-charset-secret"
        )

        with pytest.raises(ValueError):
            WebhookTriggerService().set_trigger_auth_secret(
                trigger, secret=bad_secret, kind=WebhookTriggerAuthKind.TELEGRAM
            )

    def test_registration_does_not_save_the_telegram_trigger_node_itself(
        self, default_org, fresh_service, monkeypatch
    ):
        """No signal-recursion risk to guard against: persistence lands only
        on WebhookTriggerAuth, never a `.save()` on the node."""
        node = self._make_node(
            default_org=default_org,
            path="unconditional-auth-3",
            telegram_secret_token="UserSecretC123-xxxxxxxxxxxxxxxxx",
        )
        service, _ = fresh_service()
        monkeypatch.setattr(service, "_call_telegram_api", lambda *a, **k: {"ok": True})

        save_calls = []
        original_save = TelegramTriggerNode.save

        def _tracking_save(self, *args, **kwargs):
            save_calls.append(self.pk)
            return original_save(self, *args, **kwargs)

        monkeypatch.setattr(TelegramTriggerNode, "save", _tracking_save)

        service.register_telegram_trigger(telegram_trigger_instance=node)

        assert save_calls == []

    def test_failed_setwebhook_does_not_mutate_registered_bookkeeping(
        self, default_org, fresh_service
    ):
        """If `setWebhook` fails, the (pre-existing, user-set) auth row must
        survive untouched -- there's no "created" row to roll back anymore,
        since registration never creates one; it only ever reads one the
        user already set."""
        from tables.exceptions import RegisterTelegramTriggerError

        node = self._make_node(
            default_org=default_org,
            path="rollback-setwebhook",
            telegram_secret_token="UserSecretD123-xxxxxxxxxxxxxxxxx",
        )
        service, _ = fresh_service()

        def _boom(method, api_key, endpoint, params=None):
            raise RuntimeError("Telegram API unreachable")

        service._call_telegram_api = _boom

        with pytest.raises(RegisterTelegramTriggerError):
            service.register_telegram_trigger(telegram_trigger_instance=node)

        node.refresh_from_db()
        auth = node.webhook_trigger.auth
        assert auth is not None
        assert auth.secret_id is not None
        assert auth.registered_webhook_url is None


BOT_TOKEN = "123456789:AAH-live-check-SECRET-bot-token"
TUNNEL_URL = "https://tunnel.test"
INVALID_SECRET_TOKEN = "has spaces and SECRET-value!"


def _tunnel_must_not_be_awaited(trigger):
    raise AssertionError("configuration blockers must be reported before waiting for the tunnel")


def _apply_blocker(node, blocker_code):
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
    elif blocker_code == "no_tunnel_provider":
        webhook_trigger.provider_type = None
    elif blocker_code == "public_url_not_https":
        webhook_trigger.provider_type = ProviderType.DIRECT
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
        self.webhook_info = ""

    def __call__(self, method, url, **kwargs):
        endpoint = url.rsplit("/", 1)[-1]
        self.endpoints.append(endpoint)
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
        return f"{TUNNEL_URL}/webhooks/{self.PUBLIC_ID.hex}/{self.PATH}/"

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
            webhook_trigger_service=SimpleNamespace(
                wait_for_tunnel_url_for_trigger=lambda trigger: TUNNEL_URL,
            ),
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
            provider_type=ProviderType.NGROK,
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
        assert any("has no webhook" in message for message in captured_logs)
        assert not any(BOT_TOKEN in message for message in captured_logs)

    def test_resync_keeps_a_webhook_another_node_holds_for_the_bot_key(
        self, registered_node, service, telegram_api, captured_logs
    ):
        telegram_api.webhook_info = f"{TUNNEL_URL}/webhooks/other-node-path/"

        result = service.register_telegram_trigger(telegram_trigger_instance=registered_node)

        assert result is None
        assert telegram_api.endpoints == ["getWebhookInfo"]
        assert any(
            "holds a different webhook" in message and "keeping it, see panel" in message
            for message in captured_logs
        )
        assert not any("other-node-path" in message for message in captured_logs)
        assert not any(BOT_TOKEN in message for message in captured_logs)

    def test_force_takes_the_bot_key_back_from_another_node(
        self, registered_node, service, telegram_api
    ):
        telegram_api.webhook_info = f"{TUNNEL_URL}/webhooks/other-node-path/"

        result = service.register_telegram_trigger(
            telegram_trigger_instance=registered_node, force=True
        )

        assert result == {"ok": True, "result": True}
        assert telegram_api.endpoints == ["setWebhook"]

    # http_401 is a rejected bot key: the save path keeps the skip for it too.
    @pytest.mark.parametrize(
        "failure", ["connection_error", "timeout", "http_502", "http_401", "ok_false"]
    )
    def test_resync_keeps_the_skip_when_webhook_info_is_unavailable(
        self, registered_node, service, telegram_api, captured_logs, failure, expected_url
    ):
        def _fail(url):
            if failure == "connection_error":
                raise requests.exceptions.ConnectionError(f"Max retries exceeded with url: {url}")
            if failure == "timeout":
                raise requests.exceptions.Timeout(f"Read timed out: {url}")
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
        assert any("keeping the recorded registration" in message for message in captured_logs)
        assert any("getWebhookInfo failed" in message for message in captured_logs)
        assert not any(BOT_TOKEN in message for message in captured_logs)
        registered_node.webhook_trigger.auth.refresh_from_db()
        assert registered_node.webhook_trigger.auth.registered_webhook_url == expected_url

    @pytest.mark.parametrize("force", [False, True])
    def test_unresolvable_bot_key_raises_before_any_telegram_call(
        self, registered_node, service, telegram_api, force
    ):
        from tables.models import Secret
        from tables.services.secrets.exceptions import SecretResolutionError

        Secret.objects.filter(pk=registered_node.telegram_bot_api_key_secret_id).update(
            value="not-a-fernet-token"
        )
        service.webhook_trigger_service.wait_for_tunnel_url_for_trigger = _tunnel_must_not_be_awaited

        with pytest.raises(SecretResolutionError) as exc_info:
            service.register_telegram_trigger(
                telegram_trigger_instance=registered_node, force=force
            )

        assert "not decryptable" in str(exc_info.value.detail)
        assert telegram_api.endpoints == []

    @pytest.mark.parametrize(("single_attempt", "expected_attempts"), [(False, 3), (True, 1)])
    def test_single_attempt_sends_setwebhook_once_on_connection_errors(
        self, registered_node, service, telegram_api, single_attempt, expected_attempts
    ):
        from tables.exceptions import RegisterTelegramTriggerError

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
                    single_attempt=single_attempt,
                )

        assert telegram_api.endpoints == ["setWebhook"] * expected_attempts

    @pytest.mark.parametrize("blocker_code", ["no_bot_key", "no_webhook_trigger", "no_tunnel_provider"])
    def test_half_configured_node_is_skipped_quietly_before_any_call(
        self, registered_node, service, telegram_api, blocker_code
    ):
        _apply_blocker(registered_node, blocker_code)
        service.webhook_trigger_service.wait_for_tunnel_url_for_trigger = _tunnel_must_not_be_awaited

        result = service.register_telegram_trigger(telegram_trigger_instance=registered_node)

        assert result is None
        assert telegram_api.endpoints == []

    @pytest.mark.parametrize(
        ("blocker_code", "expected_message"),
        [
            (
                "public_url_not_https",
                "Telegram needs a public https address. Set WEBHOOK_PUBLIC_BASE_URL to this "
                "server's https address, or use Ngrok.",
            ),
            (
                "auth_kind_conflict",
                "This webhook trigger's auth is already configured for a different kind "
                "(e.g. a user-set webhook-trigger secret) and cannot also be used for Telegram.",
            ),
            (
                "no_telegram_secret",
                "No Telegram secret configured for this webhook trigger. Set one via the "
                "trigger's `auth_secret_id` before registering.",
            ),
            (
                "invalid_telegram_secret",
                "Telegram secret_token must be 1-256 characters using only letters, digits, "
                "underscores, and hyphens (A-Z, a-z, 0-9, '_', '-') -- this is a constraint "
                "from Telegram's own Bot API, not EpicStaff's.",
            ),
        ],
    )
    def test_misconfigured_node_raises_the_same_error_before_waiting_for_the_tunnel(
        self,
        registered_node,
        service,
        telegram_api,
        server_without_public_https,
        blocker_code,
        expected_message,
    ):
        from tables.exceptions import TelegramRegistrationPreconditionError

        _apply_blocker(registered_node, blocker_code)
        service.webhook_trigger_service.wait_for_tunnel_url_for_trigger = _tunnel_must_not_be_awaited

        with pytest.raises(TelegramRegistrationPreconditionError) as exc_info:
            service.register_telegram_trigger(telegram_trigger_instance=registered_node)

        assert exc_info.value.status_code == 400
        assert str(exc_info.value.detail) == expected_message
        assert INVALID_SECRET_TOKEN not in str(exc_info.value.detail)
        assert telegram_api.endpoints == []

    def test_force_sends_setwebhook_without_querying_webhook_info(
        self, registered_node, service, telegram_api, expected_url
    ):
        telegram_api.webhook_info = expected_url

        result = service.register_telegram_trigger(
            telegram_trigger_instance=registered_node, force=True
        )

        assert result == {"ok": True, "result": True}
        assert telegram_api.endpoints == ["setWebhook"]
