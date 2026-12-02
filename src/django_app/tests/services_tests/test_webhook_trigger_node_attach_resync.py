"""Bug fix: `WebhookTriggerNode` had no `post_save`/`post_delete` signal
receiver, unlike `TelegramTriggerNode` (`telegram_signals.py`'s
`_resync_tunnel_registration`) and `WebhookTriggerAuth` (`webhook_signals.py`).

The realistic ordering: a `WebhookTrigger` is created FIRST and registered
(no `WebhookTriggerNode` exists yet -- the serializer/API can only pick an
EXISTING trigger, never create one for a node). Attaching a
`WebhookTriggerNode` to that already-registered trigger afterward -- or
detaching one -- must still re-push the config set via
`tables.signals.webhook_signals`, otherwise the running `webhook` service
keeps serving a stale config that doesn't reflect the trigger's `auth` (see
`webhook_routes.py`: no pushed auth means verification is skipped entirely,
fail-open).
"""

import pytest

from tables.models.graph_models import Graph, WebhookTriggerNode
from tables.models.python_models import PythonCode
from tables.models.webhook_models import WebhookTrigger
from tables.services.webhook_trigger_service import WebhookTriggerService


@pytest.mark.django_db
class TestWebhookTriggerNodeAttachRepublishesConfigs:
    def _make_python_code(self) -> PythonCode:
        return PythonCode.objects.create(
            code="def handler(event, context): return event", entrypoint="handler"
        )

    def test_attaching_webhook_trigger_node_triggers_register_webhooks(
        self, default_org, monkeypatch, django_capture_on_commit_callbacks
    ):
        trigger = WebhookTrigger.objects.create(
            path="wh-attach-resync-path",
            org=default_org,
        )

        calls = []
        monkeypatch.setattr(
            WebhookTriggerService,
            "register_webhooks",
            lambda self: calls.append("register_webhooks") or True,
        )

        graph = Graph.objects.create(name="g-wh-attach-resync", org=default_org)
        # webhook_signals' post_save handler defers the resync via
        # transaction.on_commit -- capture and run those callbacks, since the
        # default test transaction never actually commits.
        with django_capture_on_commit_callbacks(execute=True):
            WebhookTriggerNode.objects.create(
                node_name="wh-attach-resync-node",
                graph=graph,
                webhook_trigger=trigger,
                python_code=self._make_python_code(),
            )

        assert calls == ["register_webhooks"]

    def test_detaching_webhook_trigger_node_republishes_configs(
        self, default_org, monkeypatch, django_capture_on_commit_callbacks
    ):
        trigger = WebhookTrigger.objects.create(
            path="wh-detach-resync-path",
            org=default_org,
        )
        graph = Graph.objects.create(name="g-wh-detach-resync", org=default_org)
        node = WebhookTriggerNode.objects.create(
            node_name="wh-detach-resync-node",
            graph=graph,
            webhook_trigger=trigger,
            python_code=self._make_python_code(),
        )

        calls = []
        monkeypatch.setattr(
            WebhookTriggerService,
            "register_webhooks",
            lambda self: calls.append("register_webhooks") or True,
        )

        with django_capture_on_commit_callbacks(execute=True):
            node.delete()

        assert calls == ["register_webhooks"]
