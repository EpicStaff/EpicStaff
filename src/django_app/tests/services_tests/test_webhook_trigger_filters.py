"""Which trigger nodes a webhook event starts: `WebhookTriggerService.get_trigger_filters`.

1. `config_id` is the id the webhook service serves the trigger's config under,
   `"<org_id>:<registered_path>"` (built by the shared `trigger_config_id`, the same id
   as `WebhookTriggerConfigData.config_id` and `WebhookTrigger.get_config_id()`). It can
   never replace the requested path: when the registered path differs from the path in
   the URL, the request reached the wrong config and no flow may start, even if another
   trigger holds the requested path.

2. `WebhookTrigger.path` is unique per organization, so two organizations can hold the
   same path. The filter is always scoped to the organization named in `config_id`, and
   fails CLOSED -- returns None, no dispatch -- when `config_id` is missing, empty or not
   in that form (a `direct:` or `ngrok:` id from an older webhook service during a rolling
   deploy included), rather than falling back to an org-unscoped filter.
"""

import pytest
from src.shared.models import GraphData, SessionData, trigger_config_id

from rbac.models import Organization
from tables.models.graph_models import Graph, TelegramTriggerNode, WebhookTriggerNode
from tables.models.python_models import PythonCode
from tables.models.session_models import Session
from tables.models.webhook_models import WebhookTrigger
from tables.services.converter_service import ConverterService
from tables.services.session_manager_service import SessionManagerService
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.webhook_trigger_service import WebhookTriggerService


def _empty_session_data() -> SessionData:
    """Real session data with an empty graph: only the session's own records are under
    test, and a hand-made stand-in breaks as soon as production reads a new field."""
    return SessionData(
        id=1,
        org_id=1,
        audit_retention_days=0,
        graph=GraphData(name="stub", entrypoint="__end__", end_node=None),
    )


def _stub_publish(monkeypatch):
    """Stub the run_session tail (SessionData build + Redis publish)."""
    session_manager = SessionManagerService()
    monkeypatch.setattr(
        session_manager, "create_session_data", lambda session, **kwargs: _empty_session_data()
    )
    monkeypatch.setattr(
        session_manager.redis_service, "publish_session_data", lambda session_data, **kwargs: 2
    )
    return session_manager


def _make_webhook_trigger_node(*, graph: Graph, path: str):
    trigger = WebhookTrigger.objects.create(path=path, org=graph.org)
    python_code = PythonCode.objects.create(
        code="def handler(event, context): return event", entrypoint="handler"
    )
    return WebhookTriggerNode.objects.create(
        node_name=f"node_{path}",
        graph=graph,
        webhook_trigger=trigger,
        python_code=python_code,
    )


def _make_telegram_trigger_node(*, graph: Graph, path: str):
    trigger = WebhookTrigger.objects.create(path=path, org=graph.org)
    return TelegramTriggerNode.objects.create(
        node_name=f"tg_node_{path}",
        graph=graph,
        webhook_trigger=trigger,
    )


@pytest.fixture(autouse=True)
def _no_config_publish(monkeypatch):
    """Saving a trigger publishes the config set; this suite tests dispatch, not that."""
    monkeypatch.setattr(WebhookTriggerService, "register_webhooks", lambda self: True)


@pytest.mark.django_db
class TestGetTriggerFilters:
    def test_the_published_config_id_selects_its_own_trigger_in_its_own_org(self, default_org):
        """The id round trip: what Django publishes is what the webhook service sends back,
        and it scopes the filter to the trigger's organization."""
        trigger = WebhookTrigger.objects.create(path="valid_path", org=default_org)
        published_config = ConverterService().convert_webhook_trigger_to_pydantic(trigger)

        assert (
            published_config.config_id
            == trigger.get_config_id()
            == trigger_config_id(default_org.id, "valid_path")
            == f"{default_org.id}:valid_path"
        )
        assert WebhookTriggerService().get_trigger_filters(
            path="valid_path", config_id=published_config.config_id
        ) == {
            "webhook_trigger__path": "valid_path",
            "webhook_trigger__active": True,
            "webhook_trigger__is_enabled": True,
            "webhook_trigger__org_id": default_org.id,
        }

    def test_config_id_with_mismatched_registered_path_returns_none(self, default_org):
        """The config the request reached was registered for a DIFFERENT path than the
        one in the URL. Must return None -- the caller must not fall back to a
        path-only match."""
        registered_trigger = WebhookTrigger.objects.create(
            path="registered_path", org=default_org
        )

        filters = WebhookTriggerService().get_trigger_filters(
            path="requested_path", config_id=registered_trigger.get_config_id()
        )

        assert filters is None

    @pytest.mark.parametrize(
        "config_id", [None, "", "bare-config-name"], ids=["none", "empty", "no-colon"]
    )
    def test_a_config_id_naming_no_organization_fails_closed(self, config_id):
        """Paths are unique only within an organization: a path-only filter would
        start the flows of every organization holding it."""
        filters = WebhookTriggerService().get_trigger_filters(
            path="valid_path", config_id=config_id
        )

        assert filters is None

    @pytest.mark.parametrize(
        "config_id_template",
        [
            # The first two come from older webhook services still running during a
            # rolling deploy.
            "direct:{org_id}:valid_path",
            "ngrok:{org_id}:valid_path",
            "direct:valid_path",
            "not-an-int:valid_path",
            "+{org_id}:valid_path",
            "07:valid_path",
        ],
        ids=["direct", "ngrok", "pre-org", "org-not-an-int", "signed-org", "leading-zero-org"],
    )
    def test_an_id_not_in_the_org_and_path_form_fails_closed(self, default_org, config_id_template):
        """An id this code doesn't build must never fall back to an org-unscoped match,
        even when a trigger holds the path."""
        WebhookTrigger.objects.create(path="valid_path", org=default_org)

        filters = WebhookTriggerService().get_trigger_filters(
            path="valid_path", config_id=config_id_template.format(org_id=default_org.id)
        )

        assert filters is None


@pytest.mark.django_db
class TestHandleWebhookTriggerConfigIsolation:
    """A request that reached the config registered for one path, with another trigger's
    path in the URL, must start nothing."""

    def test_a_config_registered_for_another_path_starts_no_flow(self, default_org, monkeypatch):
        """The request reached the config registered for path 'p2' (config_id
        '<org>:p2'), but the URL path is 'p1'. Even though a trigger with path
        'p1' DOES exist, it wasn't reached through its own config -- no flow may start."""
        graph_1 = Graph.objects.create(name="graph-1", org=default_org)
        graph_2 = Graph.objects.create(name="graph-2", org=default_org)
        _make_webhook_trigger_node(graph=graph_1, path="p1")
        _make_webhook_trigger_node(graph=graph_2, path="p2")
        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="p1",
            payload={"m": 1},
            config_id=trigger_config_id(default_org.id, "p2"),
        )

        assert Session.objects.filter(graph=graph_1).count() == 0
        assert Session.objects.filter(graph=graph_2).count() == 0

    def test_a_trigger_reached_under_its_own_path_starts_its_flow(self, default_org, monkeypatch):
        graph_1 = Graph.objects.create(name="graph-1b", org=default_org)
        graph_2 = Graph.objects.create(name="graph-2b", org=default_org)
        _make_webhook_trigger_node(graph=graph_1, path="p1")
        _make_webhook_trigger_node(graph=graph_2, path="p2")
        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="p1",
            payload={"m": 1},
            config_id=trigger_config_id(default_org.id, "p1"),
        )

        assert Session.objects.filter(graph=graph_1).count() == 1
        assert Session.objects.filter(graph=graph_2).count() == 0

    def test_a_trigger_stored_with_a_colon_in_its_path_still_starts_its_flow(
        self, default_org, monkeypatch
    ):
        """Before path validation existed a path could hold ':'; such a trigger is still
        served, so its events must not be dropped. The update mirrors that legacy row."""
        graph = Graph.objects.create(name="graph-colon", org=default_org)
        node = _make_webhook_trigger_node(graph=graph, path="legacy")
        WebhookTrigger.objects.filter(pk=node.webhook_trigger_id).update(path="orders:extra")
        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="orders:extra",
            payload={"m": 1},
            config_id=f"{default_org.id}:orders:extra",
        )

        assert Session.objects.filter(graph=graph).count() == 1

    @pytest.mark.parametrize("old_prefix", ["direct", "ngrok"])
    def test_an_id_from_an_older_webhook_service_starts_no_flow(
        self, default_org, monkeypatch, old_prefix
    ):
        """An event from an older webhook service during a rolling deploy is dropped."""
        graph = Graph.objects.create(name="graph-old-id", org=default_org)
        _make_webhook_trigger_node(graph=graph, path="p1")
        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="p1",
            payload={"m": 1},
            config_id=f"{old_prefix}:{default_org.id}:p1",
        )

        assert Session.objects.filter(graph=graph).count() == 0

    def test_request_for_unregistered_path_starts_no_flow(self, default_org, monkeypatch):
        graph_valid = Graph.objects.create(name="graph-valid-2", org=default_org)
        _make_webhook_trigger_node(graph=graph_valid, path="valid_path")
        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="invalid_path",
            payload={"m": 1},
            config_id=trigger_config_id(default_org.id, "invalid_path"),
        )

        assert Session.objects.filter(graph=graph_valid).count() == 0


@pytest.mark.django_db
class TestHandleTelegramTriggerConfigIsolation:
    """`get_trigger_filters` is shared between `WebhookTriggerService` and
    `TelegramTriggerService` -- a `None` return (the config was registered for a
    different path than requested) must be honored by BOTH callers.
    `TelegramTriggerService.handle_telegram_trigger` must not blow up with `TypeError`
    on `TelegramTriggerNode.objects.filter(**None)`."""

    @pytest.fixture(autouse=True)
    def _mock_telegram_registration(self, monkeypatch):
        """Attaching a Telegram node registers it with Telegram; this class tests
        dispatch, not the attach signal."""
        monkeypatch.setattr(
            TelegramTriggerService,
            "register_telegram_trigger",
            lambda self, telegram_trigger_instance=None, **kwargs: None,
        )

    def test_a_config_registered_for_another_path_starts_no_flow(self, default_org, monkeypatch):
        graph_1 = Graph.objects.create(name="tg-graph-1", org=default_org)
        graph_2 = Graph.objects.create(name="tg-graph-2", org=default_org)
        _make_telegram_trigger_node(graph=graph_1, path="tg-p1")
        _make_telegram_trigger_node(graph=graph_2, path="tg-p2")
        _stub_publish(monkeypatch)

        # Must not raise, and must start no flow.
        TelegramTriggerService().handle_telegram_trigger(
            path="tg-p1",
            payload={"m": 1},
            config_id=trigger_config_id(default_org.id, "tg-p2"),
        )

        assert Session.objects.filter(graph=graph_1).count() == 0
        assert Session.objects.filter(graph=graph_2).count() == 0

    def test_a_trigger_reached_under_its_own_path_starts_its_flow(self, default_org, monkeypatch):
        graph_1 = Graph.objects.create(name="tg-graph-1b", org=default_org)
        _make_telegram_trigger_node(graph=graph_1, path="tg-p1b")
        _stub_publish(monkeypatch)

        TelegramTriggerService().handle_telegram_trigger(
            path="tg-p1b",
            payload={"m": 1},
            config_id=trigger_config_id(default_org.id, "tg-p1b"),
        )

        assert Session.objects.filter(graph=graph_1).count() == 1


@pytest.mark.django_db
class TestUnrestrictedFanOutAcrossSharedPath:
    """Auth is enforced once, upstream, by the `webhook` service against the trigger's
    single fixed strategy (see `webhook_routes.handle_webhook`) -- by the time an event
    reaches `handle_webhook_trigger`/`handle_telegram_trigger` it has already passed (or
    didn't need) that check, so dispatch is unrestricted fan-out to every node on the
    path.
    """

    @pytest.fixture(autouse=True)
    def _mock_telegram_registration(self, monkeypatch):
        monkeypatch.setattr(
            TelegramTriggerService,
            "register_telegram_trigger",
            lambda self, telegram_trigger_instance=None, **kwargs: None,
        )

    def test_webhook_dispatch_fans_out_to_every_node_on_the_shared_path(
        self, default_org, monkeypatch
    ):
        graph = Graph.objects.create(name="fanout-wh-graph", org=default_org)
        node_a = _make_webhook_trigger_node(graph=graph, path="fanout-wh-shared")
        WebhookTriggerNode.objects.create(
            node_name="fanout-wh-node-b",
            graph=graph,
            webhook_trigger=node_a.webhook_trigger,
            python_code=PythonCode.objects.create(
                code="def handler(event, context): return event", entrypoint="handler"
            ),
        )
        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="fanout-wh-shared",
            payload={"m": 1},
            config_id=trigger_config_id(default_org.id, "fanout-wh-shared"),
        )

        assert Session.objects.filter(graph=graph).count() == 2

    def test_telegram_dispatch_fans_out_to_every_node_on_the_shared_path(
        self, default_org, monkeypatch
    ):
        graph = Graph.objects.create(name="fanout-tg-graph", org=default_org)
        trigger = WebhookTrigger.objects.create(path="fanout-tg-shared", org=default_org)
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
            config_id=trigger_config_id(default_org.id, "fanout-tg-shared"),
        )

        assert Session.objects.filter(graph=graph).count() == 2


@pytest.mark.django_db
class TestCrossOrgPathCollisionIsolation:
    """Two organizations may hold the same path (it is unique per organization), so
    dispatch must reach only the organization named by the resolved `config_id`."""

    def test_a_call_starts_only_the_flows_of_the_org_its_config_belongs_to(
        self, default_org, monkeypatch
    ):
        other_org = Organization.objects.create(name="webhook-filters-other-org")
        graph_default = Graph.objects.create(name="collision-default-org-graph", org=default_org)
        graph_other = Graph.objects.create(name="collision-other-org-graph", org=other_org)
        _make_webhook_trigger_node(graph=graph_default, path="collision-shared-path")
        _make_webhook_trigger_node(graph=graph_other, path="collision-shared-path")
        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="collision-shared-path",
            payload={"m": 1},
            config_id=trigger_config_id(other_org.id, "collision-shared-path"),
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
            _make_webhook_trigger_node(graph=webhook_graph, path="no-config-webhook")
            telegram_graph = Graph.objects.create(name=f"no-config-telegram-{org.id}", org=org)
            _make_telegram_trigger_node(graph=telegram_graph, path="no-config-telegram")
            graphs += [webhook_graph, telegram_graph]
        _stub_publish(monkeypatch)

        WebhookTriggerService().handle_webhook_trigger(
            path="no-config-webhook", payload={"m": 1}, config_id=None
        )
        TelegramTriggerService().handle_telegram_trigger(
            path="no-config-telegram", payload={"m": 1}, config_id=None
        )

        assert not Session.objects.filter(graph__in=graphs).exists()
