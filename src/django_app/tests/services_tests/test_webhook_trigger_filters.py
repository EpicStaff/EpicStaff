"""Regression suite, extended for org scoping (C3).

Three related classes of the same underlying bug:

1. `WebhookTriggerService.get_trigger_filters` must never let a resolved
   tunnel config_id (e.g. "ngrok:<org_id>:<path>") clobber the real requested
   path with something else. config_id may only disambiguate provider_type
   (and now org); the real `path` argument always drives the lookup.

2. `config_id` has the shape `"<provider>:<org_id>:<registered_path>"` (==
   `BaseTunnelConfigData.unique_id`, src/shared/models/ai_providers.py) — the
   segment after the provider is the numeric id of the org that owns the
   `WebhookTrigger` the tunnel was registered for, and the final segment is
   that trigger's `path` (see `ConverterService.convert_ngrok_webhook_config_
   to_pydantic` / `convert_direct_webhook_config_to_pydantic`, which build
   `name=config.trigger.path, org_id=config.trigger.org_id`, and
   `NgrokWebhookConfig.get_redis_key()` / `DirectWebhookConfig.
   get_redis_key()`, which mirror the same format). It is NOT an arbitrary
   `NgrokWebhookConfig.name` / `DirectWebhookConfig.name` label, and
   confirming ownership never needs a DB lookup by that label — it's a direct
   string comparison between the registered path embedded in `config_id` and
   the path actually requested in the URL. If they differ, the request
   arrived via a domain/tunnel that was registered for a *different* path
   than the one in the URL, and no flow may start — even if some other
   trigger elsewhere happens to have that path.

3. C3 (this suite's coverage): `WebhookTrigger.path` is unique per
   organization, so two organizations can hold the identical path string.
   `get_trigger_filters` (a) adds `webhook_trigger__org_id` to the filter
   dict, and (b) fails CLOSED -- returns `None`, no dispatch -- when
   `config_id` is missing, empty, has no colon, or has an unknown provider
   or a missing/unparseable org segment, rather than falling back to an
   org-unscoped filter. See `TestCrossOrgPathCollisionIsolation`.
"""

import pytest
from src.shared.models import GraphData, SessionData

from tables.models.graph_models import Graph, TelegramTriggerNode, WebhookTriggerNode
from tables.models.python_models import PythonCode
from rbac.models import Organization
from tables.models.session_models import Session
from tables.models.webhook_models import (
    DirectWebhookConfig,
    NgrokWebhookConfig,
    ProviderType,
    WebhookTrigger,
)
from tables.services.session_manager_service import SessionManagerService
from tables.services.secrets import secret_service
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.webhook_trigger_service import WebhookTriggerService


def _empty_session_data() -> SessionData:
    """Real session data with an empty graph: only the session's own records are under
    test, and a hand-made stand-in breaks as soon as production reads a new field."""
    return SessionData(id=1, org_id=1, audit_retention_days=0, graph=GraphData(name="stub", entrypoint="__end__", end_node=None))


def _stub_publish(monkeypatch):
    """Stub the run_session tail (SessionData build + Redis publish)."""
    sm = SessionManagerService()
    monkeypatch.setattr(
        sm, "create_session_data", lambda session, **kwargs: _empty_session_data()
    )
    monkeypatch.setattr(
        sm.redis_service, "publish_session_data", lambda session_data, **kwargs: 2
    )
    return sm


def _make_webhook_trigger_node(*, graph: Graph, path: str, provider_type=None):
    trigger = WebhookTrigger.objects.create(
        path=path, provider_type=provider_type, org=graph.org
    )
    python_code = PythonCode.objects.create(
        code="def handler(event, context): return event", entrypoint="handler"
    )
    return WebhookTriggerNode.objects.create(
        node_name=f"node_{path}",
        graph=graph,
        webhook_trigger=trigger,
        python_code=python_code,
    )


def _make_telegram_trigger_node(*, graph: Graph, path: str, provider_type=None):
    trigger = WebhookTrigger.objects.create(
        path=path, provider_type=provider_type, org=graph.org
    )
    return TelegramTriggerNode.objects.create(
        node_name=f"tg_node_{path}",
        graph=graph,
        webhook_trigger=trigger,
    )


def _registered_config_id(provider: str, trigger: WebhookTrigger) -> str:
    """Build a `config_id` the way it's actually produced in production:
    `"<provider>:<org_id>:<registered_path>"` (== `BaseTunnelConfigData.
    unique_id`), where `org_id`/`registered_path` come from the trigger the
    tunnel was registered for (see module docstring) — NOT a config's
    `.name` label."""
    return f"{provider}:{trigger.org_id}:{trigger.path}"


@pytest.mark.django_db
class TestGetTriggerFilters:
    def test_config_id_with_matching_registered_path_adds_provider_type_and_org(
        self, default_org
    ):
        """The tunnel's registered path (embedded in config_id) matches the
        requested path — provider_type and org_id are added, nothing is
        rejected."""
        service = WebhookTriggerService()
        trigger = WebhookTrigger.objects.create(
            path="valid_path", provider_type=ProviderType.NGROK, org=default_org
        )
        secret = secret_service.create(
            text="tok", org=default_org, name="some-unrelated-config-secret"
        )
        NgrokWebhookConfig.objects.create(
            name="some-unrelated-config-name",
            auth_token_secret=secret,
            trigger=trigger,
        )

        filters = service.get_trigger_filters(
            path="valid_path",
            config_id=_registered_config_id(ProviderType.NGROK, trigger),
        )

        assert filters == {
            "webhook_trigger__path": "valid_path",
            "webhook_trigger__active": True,
            "webhook_trigger__is_enabled": True,
            "webhook_trigger__provider_type": "ngrok",
            "webhook_trigger__org_id": default_org.id,
        }

    def test_config_id_with_mismatched_registered_path_returns_none(
        self, default_org
    ):
        """Cross-config repro: the tunnel/domain the request arrived on was
        registered for a DIFFERENT path than the one in the URL. Must return
        None — the caller must not fall back to a path-only match."""
        service = WebhookTriggerService()
        registered_trigger = WebhookTrigger.objects.create(
            path="registered_path", provider_type=ProviderType.NGROK, org=default_org
        )

        filters = service.get_trigger_filters(
            path="requested_path",
            config_id=_registered_config_id(ProviderType.NGROK, registered_trigger),
        )

        assert filters is None

    def test_config_id_with_matching_registered_path_direct(self, default_org):
        """Same rule for the direct provider: the registered path is the trigger's own
        path, the only thing the check compares."""
        service = WebhookTriggerService()
        trigger = WebhookTrigger.objects.create(
            path="n1", provider_type=ProviderType.DIRECT, org=default_org
        )
        DirectWebhookConfig.objects.create(trigger=trigger)

        filters = service.get_trigger_filters(
            path="n1",
            config_id=_registered_config_id(ProviderType.DIRECT, trigger),
        )

        assert filters == {
            "webhook_trigger__path": "n1",
            "webhook_trigger__active": True,
            "webhook_trigger__is_enabled": True,
            "webhook_trigger__provider_type": "direct",
            "webhook_trigger__org_id": default_org.id,
        }

    def test_config_id_with_mismatched_registered_path_returns_none_direct(
        self, default_org
    ):
        service = WebhookTriggerService()
        registered_trigger = WebhookTrigger.objects.create(
            path="registered_path",
            provider_type=ProviderType.DIRECT,
            org=default_org,
        )

        filters = service.get_trigger_filters(
            path="requested_path",
            config_id=_registered_config_id(
                ProviderType.DIRECT, registered_trigger
            ),
        )

        assert filters is None

    @pytest.mark.parametrize(
        "config_id", [None, "", "bare-config-name"], ids=["none", "empty", "no-colon"]
    )
    def test_a_config_id_naming_no_organization_fails_closed(self, config_id):
        """Paths are unique only within an organization: a path-only filter would
        start the flows of every organization holding it."""
        service = WebhookTriggerService()

        filters = service.get_trigger_filters(path="valid_path", config_id=config_id)

        assert filters is None

    def test_unknown_provider_prefix_fails_closed(self):
        """C3 hardening: a `config_id` that claims to identify a specific
        resolved tunnel (it has a colon) but names a provider this code
        doesn't recognize must never fall back to an org-unscoped match --
        that is exactly the kind of value that must never be trusted to
        skip org scoping."""
        service = WebhookTriggerService()

        filters = service.get_trigger_filters(
            path="valid_path", config_id="unknown-provider:some-name"
        )

        assert filters is None

    def test_legacy_2part_config_id_with_known_provider_fails_closed(self):
        """C3: a `config_id` with a recognized provider prefix but missing
        the org segment (the pre-fix 2-part shape) must be rejected outright
        -- never silently treated as an org-unscoped path-only match."""
        service = WebhookTriggerService()

        filters = service.get_trigger_filters(
            path="valid_path", config_id="ngrok:valid_path"
        )

        assert filters is None

    def test_config_id_with_unparseable_org_segment_fails_closed(self, default_org):
        service = WebhookTriggerService()

        filters = service.get_trigger_filters(
            path="valid_path", config_id="ngrok:not-an-int:valid_path"
        )

        assert filters is None


@pytest.mark.django_db
class TestHandleWebhookTriggerConfigIsolation:
    """Reproduces the cross-config scenario: two ngrok configs each
    have their own domain and their own trigger/path. Hitting one domain's
    tunnel (registered for its own path) with the OTHER trigger's path in
    the URL must start nothing."""

    def test_wrong_domain_registered_path_for_requested_path_starts_no_flow(
        self, default_org, monkeypatch
    ):
        """The literal repro: the request arrived via the tunnel registered
        for path 'p2' (config_id 'ngrok:<org>:p2'), but the URL path is 'p1'.
        Even though a trigger with path 'p1' DOES exist, it wasn't reached
        through its own tunnel — no flow may start."""
        graph_1 = Graph.objects.create(name="graph-1", org=default_org)
        graph_2 = Graph.objects.create(name="graph-2", org=default_org)

        _make_webhook_trigger_node(
            graph=graph_1, path="p1", provider_type=ProviderType.NGROK
        )
        _make_webhook_trigger_node(
            graph=graph_2, path="p2", provider_type=ProviderType.NGROK
        )

        _stub_publish(monkeypatch)

        # config_id encodes the path the *tunnel* was registered for (p2),
        # not the path in the URL (p1).
        WebhookTriggerService().handle_webhook_trigger(
            path="p1",
            payload={"m": 1},
            config_id=f"ngrok:{default_org.id}:p2",
        )

        assert Session.objects.filter(graph=graph_1).count() == 0
        assert Session.objects.filter(graph=graph_2).count() == 0

    def test_correct_domain_and_own_path_starts_flow(self, default_org, monkeypatch):
        """No regression: hitting a tunnel registered for its own path still
        starts the flow."""
        graph_1 = Graph.objects.create(name="graph-1b", org=default_org)
        graph_2 = Graph.objects.create(name="graph-2b", org=default_org)

        _make_webhook_trigger_node(
            graph=graph_1, path="p1", provider_type=ProviderType.NGROK
        )
        _make_webhook_trigger_node(
            graph=graph_2, path="p2", provider_type=ProviderType.NGROK
        )

        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="p1",
            payload={"m": 1},
            config_id=f"ngrok:{default_org.id}:p1",
        )

        assert Session.objects.filter(graph=graph_1).count() == 1
        assert Session.objects.filter(graph=graph_2).count() == 0

    def test_direct_trigger_reached_under_its_own_path_starts_flow(self, default_org, monkeypatch):
        """A direct trigger is registered under its path, so the webhook service
        reports config_id 'direct:<org>:n1', and that id must start the flow."""
        graph = Graph.objects.create(name="flow-5-repro", org=default_org)
        node = _make_webhook_trigger_node(
            graph=graph, path="n1", provider_type=ProviderType.DIRECT
        )
        DirectWebhookConfig.objects.create(trigger=node.webhook_trigger)

        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="n1",
            payload={"m": 1},
            config_id=f"direct:{default_org.id}:n1",
        )

        assert Session.objects.filter(graph=graph).count() == 1

    def test_request_for_unregistered_path_starts_no_flow(self, default_org, monkeypatch):
        graph_valid = Graph.objects.create(name="graph-valid-2", org=default_org)

        _make_webhook_trigger_node(
            graph=graph_valid, path="valid_path", provider_type=ProviderType.NGROK
        )

        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="invalid_path",
            payload={"m": 1},
            config_id=f"ngrok:{default_org.id}:invalid_path",
        )

        assert Session.objects.filter(graph=graph_valid).count() == 0


@pytest.mark.django_db
class TestHandleTelegramTriggerConfigIsolation:
    """`get_trigger_filters` is shared between `WebhookTriggerService` and
    `TelegramTriggerService` — a `None` return (config resolved to a tunnel
    registered for a different path than requested) must be honored by BOTH
    callers. `TelegramTriggerService.handle_telegram_trigger` must not blow
    up with `TypeError` on `TelegramTriggerNode.objects.filter(**None)` when
    the same cross-config mismatch occurs for a Telegram trigger."""

    @pytest.fixture(autouse=True)
    def _mock_telegram_signal_side_effects(self, monkeypatch):
        """`_make_telegram_trigger_node()` calls `TelegramTriggerNode.objects.create()`,
        which fires `telegram_signals.telegram_trigger_post_save_handler` --
        a REAL `WebhookTriggerService().register_webhooks()` Redis publish
        and a REAL outbound Telegram API call via
        `TelegramTriggerService().register_telegram_trigger()`. Stub both;
        this class tests `get_trigger_filters`/`handle_telegram_trigger`
        dispatch, not the attach signal."""
        monkeypatch.setattr(WebhookTriggerService, "register_webhooks", lambda self: True)
        monkeypatch.setattr(
            TelegramTriggerService,
            "register_telegram_trigger",
            lambda self, telegram_trigger_instance=None, **kwargs: None,
        )

    def test_wrong_domain_registered_path_for_requested_path_starts_no_flow(
        self, default_org, monkeypatch
    ):
        graph_1 = Graph.objects.create(name="tg-graph-1", org=default_org)
        graph_2 = Graph.objects.create(name="tg-graph-2", org=default_org)

        _make_telegram_trigger_node(
            graph=graph_1, path="tg-p1", provider_type=ProviderType.NGROK
        )
        _make_telegram_trigger_node(
            graph=graph_2, path="tg-p2", provider_type=ProviderType.NGROK
        )

        _stub_publish(monkeypatch)

        # Must not raise, and must start no flow.
        TelegramTriggerService().handle_telegram_trigger(
            path="tg-p1",
            payload={"m": 1},
            config_id=f"ngrok:{default_org.id}:tg-p2",
        )

        assert Session.objects.filter(graph=graph_1).count() == 0
        assert Session.objects.filter(graph=graph_2).count() == 0

    def test_correct_domain_and_own_path_starts_flow(self, default_org, monkeypatch):
        graph_1 = Graph.objects.create(name="tg-graph-1b", org=default_org)

        _make_telegram_trigger_node(
            graph=graph_1, path="tg-p1b", provider_type=ProviderType.NGROK
        )

        _stub_publish(monkeypatch)

        TelegramTriggerService().handle_telegram_trigger(
            path="tg-p1b",
            payload={"m": 1},
            config_id=f"ngrok:{default_org.id}:tg-p1b",
        )

        assert Session.objects.filter(graph=graph_1).count() == 1


@pytest.mark.django_db
class TestUnrestrictedFanOutAcrossSharedPath:
    """Auth is now enforced once, upstream, by the `webhook` service against
    the trigger's single fixed strategy (see `webhook_routes.handle_webhook`)
    -- by the time an event reaches `handle_webhook_trigger`/
    `handle_telegram_trigger` it has already passed (or didn't need) that
    check, so dispatch is unrestricted fan-out to every node on the path,
    with no per-node restriction parameter left to test.
    """

    @pytest.fixture(autouse=True)
    def _mock_telegram_signal_side_effects(self, monkeypatch):
        monkeypatch.setattr(WebhookTriggerService, "register_webhooks", lambda self: True)
        monkeypatch.setattr(
            TelegramTriggerService,
            "register_telegram_trigger",
            lambda self, telegram_trigger_instance=None, **kwargs: None,
        )

    def test_webhook_dispatch_fans_out_to_every_node_on_the_shared_path(
        self, default_org, monkeypatch
    ):
        graph = Graph.objects.create(name="fanout-wh-graph", org=default_org)
        node_a = _make_webhook_trigger_node(
            graph=graph, path="fanout-wh-shared", provider_type=ProviderType.NGROK
        )
        python_code = PythonCode.objects.create(
            code="def handler(event, context): return event", entrypoint="handler"
        )
        WebhookTriggerNode.objects.create(
            node_name="fanout-wh-node-b",
            graph=graph,
            webhook_trigger=node_a.webhook_trigger,
            python_code=python_code,
        )

        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="fanout-wh-shared",
            payload={"m": 1},
            config_id=f"ngrok:{default_org.id}:fanout-wh-shared",
        )

        assert Session.objects.filter(graph=graph).count() == 2

    def test_telegram_dispatch_fans_out_to_every_node_on_the_shared_path(
        self, default_org, monkeypatch
    ):
        graph = Graph.objects.create(name="fanout-tg-graph", org=default_org)
        trigger = WebhookTrigger.objects.create(
            path="fanout-tg-shared", provider_type=ProviderType.NGROK, org=default_org
        )
        TelegramTriggerNode.objects.create(
            node_name="fanout-tg-node-a", graph=graph, webhook_trigger=trigger
        )
        TelegramTriggerNode.objects.create(
            node_name="fanout-tg-node-b", graph=graph, webhook_trigger=trigger
        )

        _stub_publish(monkeypatch)

        TelegramTriggerService().handle_telegram_trigger(
            path="fanout-tg-shared",
            payload={"m": 1},
            config_id=f"ngrok:{default_org.id}:fanout-tg-shared",
        )

        assert Session.objects.filter(graph=graph).count() == 2


@pytest.mark.django_db
class TestCrossOrgPathCollisionIsolation:
    """Two organizations may hold the same path (it is unique per organization), so
    dispatch must reach only the organization named by the resolved `config_id`."""

    @pytest.fixture(autouse=True)
    def _mock_signal_side_effects(self, monkeypatch):
        monkeypatch.setattr(WebhookTriggerService, "register_webhooks", lambda self: True)

    def test_a_call_starts_only_the_flows_of_the_org_its_tunnel_belongs_to(
        self, default_org, monkeypatch
    ):
        other_org = Organization.objects.create(name="webhook-filters-other-org")
        graph_default = Graph.objects.create(name="collision-default-org-graph", org=default_org)
        graph_other = Graph.objects.create(name="collision-other-org-graph", org=other_org)
        _make_webhook_trigger_node(
            graph=graph_default, path="collision-shared-path", provider_type=ProviderType.DIRECT
        )
        _make_webhook_trigger_node(
            graph=graph_other, path="collision-shared-path", provider_type=ProviderType.DIRECT
        )
        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="collision-shared-path",
            payload={"m": 1},
            config_id=f"direct:{other_org.id}:collision-shared-path",
        )

        assert Session.objects.filter(graph=graph_other).count() == 1
        assert Session.objects.filter(graph=graph_default).count() == 0

    def test_an_event_without_a_config_id_starts_no_flow_in_any_org(
        self, default_org, monkeypatch
    ):
        other_org = Organization.objects.create(name="webhook-filters-no-config-org")
        monkeypatch.setattr(
            TelegramTriggerService,
            "register_telegram_trigger",
            lambda self, telegram_trigger_instance=None, **kwargs: None,
        )
        graphs = []
        for org in (default_org, other_org):
            webhook_graph = Graph.objects.create(name=f"no-config-webhook-{org.id}", org=org)
            _make_webhook_trigger_node(
                graph=webhook_graph, path="no-config-webhook", provider_type=ProviderType.DIRECT
            )
            telegram_graph = Graph.objects.create(name=f"no-config-telegram-{org.id}", org=org)
            _make_telegram_trigger_node(
                graph=telegram_graph, path="no-config-telegram", provider_type=ProviderType.DIRECT
            )
            graphs += [webhook_graph, telegram_graph]
        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="no-config-webhook", payload={"m": 1}, config_id=None
        )
        TelegramTriggerService().handle_telegram_trigger(
            path="no-config-telegram", payload={"m": 1}, config_id=None
        )

        assert not Session.objects.filter(graph__in=graphs).exists()
