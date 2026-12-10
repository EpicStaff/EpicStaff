"""A trigger's `WebhookTriggerAuth` lives exactly as long as a trigger node of its kind
uses the trigger.

Detaching, repointing or deleting the LAST `WebhookTriggerNode`/`TelegramTriggerNode` of a
kind clears that kind's auth row -- otherwise the kind stays locked with no node left to
justify it. Another node of the kind still on the trigger, a delete-and-recreate in one
transaction, and a flow in the recycle bin all keep it.
"""

import pytest

from rbac.models import Organization
from tables.models.graph_models import Graph, TelegramTriggerNode, WebhookTriggerNode
from tables.models.python_models import PythonCode
from tables.models.webhook_models import (
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)

NODE_KINDS = pytest.mark.parametrize(
    "node_model, kind",
    [
        (TelegramTriggerNode, WebhookTriggerAuthKind.TELEGRAM),
        (WebhookTriggerNode, WebhookTriggerAuthKind.WEBHOOK),
    ],
    ids=["telegram", "webhook"],
)


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org NodeAuthOrphanCleanup")


@pytest.fixture
def graph(org):
    return Graph.objects.create(name="g-orphan-cleanup", org=org)


def _trigger_with_auth(org, path, kind):
    trigger = WebhookTrigger.objects.create(path=path, org=org)
    WebhookTriggerAuth.objects.create(trigger=trigger, kind=kind)
    return trigger


def _make_node(node_model, graph, trigger, name="Trigger"):
    fields = {"node_name": name, "graph": graph, "webhook_trigger": trigger}
    if node_model is WebhookTriggerNode:
        fields["python_code"] = PythonCode.objects.create(
            code="def handler(event, context): return event", entrypoint="handler"
        )
    return node_model.objects.create(**fields)


def _detach(node, other_trigger):
    node.webhook_trigger = None
    node.save()


def _repoint(node, other_trigger):
    node.webhook_trigger = other_trigger
    node.save()


def _delete(node, other_trigger):
    node.delete()


@pytest.mark.django_db
@pytest.mark.usefixtures("mock_telegram_service")
class TestTriggerNodeAuthOrphanCleanup:
    @NODE_KINDS
    @pytest.mark.parametrize("remove", [_detach, _repoint, _delete], ids=["detach", "repoint", "delete"])
    def test_removing_the_last_node_of_a_kind_clears_its_auth(
        self, org, graph, node_model, kind, remove, django_capture_on_commit_callbacks
    ):
        trigger = _trigger_with_auth(org, "orphan-last", kind)
        other_trigger = WebhookTrigger.objects.create(path="orphan-other", org=org)
        node = _make_node(node_model, graph, trigger)

        with django_capture_on_commit_callbacks(execute=True):
            remove(node, other_trigger)

        assert not WebhookTriggerAuth.objects.filter(trigger=trigger).exists()

    @NODE_KINDS
    def test_detaching_one_of_two_nodes_sharing_a_trigger_keeps_the_auth(
        self, org, graph, node_model, kind, django_capture_on_commit_callbacks
    ):
        """More than one node of a kind may share one trigger (same-type fan-out)."""
        trigger = _trigger_with_auth(org, "orphan-shared", kind)
        node_a = _make_node(node_model, graph, trigger, name="A")
        _make_node(node_model, graph, trigger, name="B")

        with django_capture_on_commit_callbacks(execute=True):
            _detach(node_a, None)

        assert WebhookTriggerAuth.objects.get(trigger=trigger).kind == kind

    @NODE_KINDS
    def test_a_node_deleted_and_recreated_in_one_transaction_keeps_the_auth(
        self, org, graph, node_model, kind, django_capture_on_commit_callbacks
    ):
        """The orphan check runs at commit: version restore and import replace do this."""
        trigger = _trigger_with_auth(org, "orphan-recreate", kind)
        node = _make_node(node_model, graph, trigger)

        with django_capture_on_commit_callbacks(execute=True):
            node.delete()
            _make_node(node_model, graph, trigger)

        assert WebhookTriggerAuth.objects.filter(trigger=trigger, kind=kind).exists()

    @NODE_KINDS
    def test_binning_the_flow_keeps_the_auth_and_purging_it_frees_it(
        self, org, graph, node_model, kind, django_capture_on_commit_callbacks
    ):
        """A binned node still claims the auth so a restore can register it again."""
        trigger = _trigger_with_auth(org, "orphan-binned", kind)
        _make_node(node_model, graph, trigger)

        with django_capture_on_commit_callbacks(execute=True):
            graph.delete()

        assert WebhookTriggerAuth.objects.filter(trigger=trigger, kind=kind).exists()

        with django_capture_on_commit_callbacks(execute=True):
            Graph.all_objects.get(pk=graph.pk).purge()

        assert not WebhookTriggerAuth.objects.filter(trigger=trigger, kind=kind).exists()
