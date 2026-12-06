"""Creating or editing a trigger node (webhook, Telegram, schedule) needs Run on its flow.

A trigger node starts flow runs by itself, so the bulk flow save and the three
trigger node viewsets require Run (USE) on the node's flow on top of Edit. Deleting a
trigger node, and saving a flow without touching one, keep working without Run.
Another org's flow or node, and a missing id, are a 404 for every caller, before
any Run 403. Editing a webhook trigger needs Run on every flow using it; copying a
flow with trigger nodes needs Run in the Default Actions for flows; bringing trigger
nodes back into a flow that exists (recycle-bin restore, version restore, replacing
or partial import) needs Run on that flow.
"""

from types import SimpleNamespace

import pytest
from django.urls import reverse
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.graph_versioning.services import GraphVersioningService
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import Graph, PythonCode, WebhookTrigger
from tables.models.graph_models import (
    PythonNode,
    ScheduleTriggerNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.entity_permission_fixtures import client_of, give_rule, make_role
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

TRIGGER_CODE = "trigger_nodes_require_use_permission"
RECREATE_CODE = "flow_with_trigger_nodes_requires_use_permission"
EDITOR = Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE
PYTHON_CODE_DATA = {
    "code": "def main(**kwargs):\n    return None\n",
    "entrypoint": "main",
    "libraries": [],
    "global_kwargs": {},
}


@pytest.fixture(autouse=True)
def _no_telegram_calls(mock_telegram_service):
    """Telegram node saves register the bot with Telegram; never under test here."""


@pytest.fixture
def editor_client(custom_role_client, acme):
    return custom_role_client(acme, {ResourceType.FLOWS: EDITOR}, "trigger-editor-no-use")


@pytest.fixture
def runner_editor_client(custom_role_client, acme):
    return custom_role_client(
        acme, {ResourceType.FLOWS: EDITOR | Permission.USE}, "trigger-editor-use"
    )


@pytest.fixture
def acme_graph(acme):
    return Graph.objects.create(name="trigger-use-acme-flow", org=acme)


def _webhook_node(graph):
    return WebhookTriggerNode.objects.create(
        graph=graph,
        node_name="Incoming",
        python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
    )


def _telegram_node(graph):
    return TelegramTriggerNode.objects.create(graph=graph, node_name="Bot")


def _schedule_node(graph):
    return ScheduleTriggerNode.objects.create(graph=graph, node_name="Hourly")


def _webhook_node_payload(graph):
    return {"graph": graph.id, "node_name": "New", "python_code": PYTHON_CODE_DATA, "metadata": {}}


def _telegram_node_payload(graph):
    return {"graph": graph.id, "node_name": "New", "fields": []}


def _plain_node_payload(graph):
    return {"graph": graph.id, "node_name": "New"}


# One row per trigger node type: its model, its bulk-save list, its viewset
# basename, a stored node and the body that creates one.
TRIGGER_TYPES = [
    pytest.param(
        WebhookTriggerNode,
        "webhook_trigger_node_list",
        "webhooktriggernode",
        _webhook_node,
        _webhook_node_payload,
        id="webhook",
    ),
    pytest.param(
        TelegramTriggerNode,
        "telegram_trigger_node_list",
        "telegramtriggernode",
        _telegram_node,
        _telegram_node_payload,
        id="telegram",
    ),
    pytest.param(
        ScheduleTriggerNode,
        "schedule_trigger_node_list",
        "scheduletriggernode",
        _schedule_node,
        _plain_node_payload,
        id="schedule",
    ),
]
TRIGGER_TYPE_ARGS = ("model", "list_key", "basename", "make_node", "make_payload")


def _save_url(graph):
    return reverse("graphs-save-flow", args=[graph.id])


def _assert_trigger_denied(response):
    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.data["code"] == TRIGGER_CODE


# ── POST /api/graphs/<id>/save/ ──────────────────────────────────────────────


@pytest.mark.django_db
class TestBulkSave:
    @pytest.mark.parametrize(TRIGGER_TYPE_ARGS, TRIGGER_TYPES)
    def test_creating_a_trigger_node_without_use_gets_403_and_writes_nothing(
        self, editor_client, acme_graph, model, list_key, basename, make_node, make_payload
    ):
        payload = {
            "save_version": acme_graph.save_version,
            list_key: [make_payload(acme_graph)],
            "python_node_list": [{"graph": acme_graph.id, "python_code": PYTHON_CODE_DATA}],
        }

        response = editor_client.post(_save_url(acme_graph), payload, format="json")

        _assert_trigger_denied(response)
        assert not model.objects.filter(graph=acme_graph).exists()
        assert not PythonNode.objects.filter(graph=acme_graph).exists()
        acme_graph.refresh_from_db()
        assert acme_graph.save_version == payload["save_version"]

    def test_moving_a_trigger_node_without_use_gets_403(self, editor_client, acme_graph):
        schedule_node = _schedule_node(acme_graph)
        metadata_before = schedule_node.metadata
        payload = {
            "save_version": acme_graph.save_version,
            "schedule_trigger_node_list": [
                {
                    "id": schedule_node.id,
                    "graph": acme_graph.id,
                    "node_name": schedule_node.node_name,
                    "metadata": {"position": {"x": 10, "y": 20}},
                }
            ],
        }

        response = editor_client.post(_save_url(acme_graph), payload, format="json")

        _assert_trigger_denied(response)
        schedule_node.refresh_from_db()
        assert schedule_node.metadata == metadata_before

    def test_saving_without_trigger_nodes_needs_no_use(self, editor_client, acme_graph):
        payload = {
            "save_version": acme_graph.save_version,
            "python_node_list": [{"graph": acme_graph.id, "python_code": PYTHON_CODE_DATA}],
        }

        response = editor_client.post(_save_url(acme_graph), payload, format="json")

        assert response.status_code == status.HTTP_200_OK, response.content
        assert PythonNode.objects.filter(graph=acme_graph).count() == 1

    def test_deleting_a_trigger_node_needs_no_use(self, editor_client, acme_graph):
        schedule_node = _schedule_node(acme_graph)
        payload = {
            "save_version": acme_graph.save_version,
            "deleted": {"schedule_trigger_node_ids": [schedule_node.id]},
        }

        response = editor_client.post(_save_url(acme_graph), payload, format="json")

        assert response.status_code == status.HTTP_200_OK, response.content
        assert not ScheduleTriggerNode.objects.filter(pk=schedule_node.pk).exists()

    @pytest.mark.parametrize(TRIGGER_TYPE_ARGS, TRIGGER_TYPES)
    def test_creating_a_trigger_node_with_use_succeeds(
        self, runner_editor_client, acme_graph, model, list_key, basename, make_node, make_payload
    ):
        payload = {"save_version": acme_graph.save_version, list_key: [make_payload(acme_graph)]}

        response = runner_editor_client.post(_save_url(acme_graph), payload, format="json")

        assert response.status_code == status.HTTP_200_OK, response.content
        assert model.objects.filter(graph=acme_graph, node_name="New").exists()

    @pytest.mark.parametrize(
        ("flows_permissions", "expected_status"),
        [
            pytest.param(EDITOR, status.HTTP_403_FORBIDDEN, id="without-use"),
            pytest.param(EDITOR | Permission.USE, status.HTTP_200_OK, id="with-use"),
        ],
    )
    def test_a_user_api_key_acts_with_its_owners_role(
        self, custom_role_client, acme, acme_graph, flows_permissions, expected_status
    ):
        client = custom_role_client(
            acme, {ResourceType.FLOWS: flows_permissions}, "bulk-key", via_api_key=True
        )
        payload = {
            "save_version": acme_graph.save_version,
            "schedule_trigger_node_list": [_plain_node_payload(acme_graph)],
        }

        response = client.post(_save_url(acme_graph), payload, format="json")

        assert response.status_code == expected_status, response.content
        if expected_status == status.HTTP_403_FORBIDDEN:
            assert response.data["code"] == TRIGGER_CODE
        assert ScheduleTriggerNode.objects.filter(graph=acme_graph).exists() == (
            expected_status == status.HTTP_200_OK
        )

    def test_superadmin_needs_no_role(self, org_client_as, superadmin, acme, acme_graph):
        payload = {
            "save_version": acme_graph.save_version,
            "schedule_trigger_node_list": [_plain_node_payload(acme_graph)],
        }

        response = org_client_as(superadmin, acme).post(
            _save_url(acme_graph), payload, format="json"
        )

        assert response.status_code == status.HTTP_200_OK, response.content
        assert ScheduleTriggerNode.objects.filter(graph=acme_graph).exists()

    def test_foreign_flow_is_404_not_the_trigger_403(self, editor_client, beta):
        beta_graph = Graph.objects.create(name="trigger-use-beta-flow", org=beta)
        payload = {
            "save_version": beta_graph.save_version,
            "schedule_trigger_node_list": [_plain_node_payload(beta_graph)],
        }

        response = editor_client.post(_save_url(beta_graph), payload, format="json")

        assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
        assert not ScheduleTriggerNode.objects.filter(graph=beta_graph).exists()


# ── /api/{webhook,telegram,schedule}-trigger-nodes/ ──────────────────────────


@pytest.mark.django_db
class TestTriggerNodeViewSets:
    @pytest.mark.parametrize("via_api_key", [False, True], ids=["session", "user-api-key"])
    @pytest.mark.parametrize(TRIGGER_TYPE_ARGS, TRIGGER_TYPES)
    def test_create_without_use_gets_403(
        self,
        custom_role_client,
        acme,
        acme_graph,
        model,
        list_key,
        basename,
        make_node,
        make_payload,
        via_api_key,
    ):
        client = custom_role_client(
            acme, {ResourceType.FLOWS: EDITOR}, "create-no-use", via_api_key=via_api_key
        )

        response = client.post(reverse(f"{basename}-list"), make_payload(acme_graph), format="json")

        _assert_trigger_denied(response)
        assert not model.objects.exists()

    @pytest.mark.parametrize("method", ["put", "patch"])
    @pytest.mark.parametrize(TRIGGER_TYPE_ARGS, TRIGGER_TYPES)
    def test_update_without_use_gets_403(
        self,
        editor_client,
        acme_graph,
        mock_telegram_service,
        model,
        list_key,
        basename,
        make_node,
        make_payload,
        method,
    ):
        node = make_node(acme_graph)
        mock_telegram_service.reset_mock()

        response = getattr(editor_client, method)(
            reverse(f"{basename}-detail", args=[node.id]),
            {"graph": acme_graph.id, "node_name": "Renamed"},
            format="json",
        )

        _assert_trigger_denied(response)
        node.refresh_from_db()
        assert node.node_name != "Renamed"
        mock_telegram_service.assert_not_called()

    @pytest.mark.parametrize(
        ("method", "body"),
        [
            pytest.param("put", {}, id="put-missing-fields"),
            pytest.param("patch", {"graph": "not-an-id"}, id="patch-invalid-field"),
            pytest.param(
                "patch", {"node_name": "Renamed", "content_hash": "stale"}, id="patch-stale-hash"
            ),
        ],
    )
    @pytest.mark.parametrize(TRIGGER_TYPE_ARGS, TRIGGER_TYPES)
    def test_without_use_any_body_on_an_own_node_gets_the_same_403(
        self,
        editor_client,
        acme_graph,
        model,
        list_key,
        basename,
        make_node,
        make_payload,
        method,
        body,
    ):
        """The USE check comes before the body is validated and before the content
        hash precondition, so a caller without USE always gets the USE 403."""
        node = make_node(acme_graph)

        response = getattr(editor_client, method)(
            reverse(f"{basename}-detail", args=[node.id]), body, format="json"
        )

        _assert_trigger_denied(response)
        node.refresh_from_db()
        assert node.node_name != "Renamed"

    @pytest.mark.parametrize("client_fixture", ["editor_client", "runner_editor_client"])
    @pytest.mark.parametrize("method", ["put", "patch"])
    @pytest.mark.parametrize(TRIGGER_TYPE_ARGS, TRIGGER_TYPES)
    def test_another_orgs_node_or_a_missing_id_is_404_with_or_without_use(
        self,
        request,
        beta,
        model,
        list_key,
        basename,
        make_node,
        make_payload,
        method,
        client_fixture,
    ):
        client = request.getfixturevalue(client_fixture)
        node = make_node(Graph.objects.create(name="trigger-use-beta-flow", org=beta))
        body = {"graph": node.graph_id, "node_name": "Renamed"}

        foreign = getattr(client, method)(
            reverse(f"{basename}-detail", args=[node.id]), body, format="json"
        )
        missing = getattr(client, method)(
            reverse(f"{basename}-detail", args=[999_999]), body, format="json"
        )

        assert foreign.status_code == status.HTTP_404_NOT_FOUND, foreign.content
        assert missing.status_code == status.HTTP_404_NOT_FOUND, missing.content
        node.refresh_from_db()
        assert node.node_name != "Renamed"

    def test_register_webhook_without_use_gets_403_and_sends_nothing(
        self, editor_client, acme_graph, mocker
    ):
        register = mocker.patch.object(TelegramTriggerService, "register_webhook_explicitly")

        response = editor_client.post(
            reverse("telegramtriggernode-register-webhook", args=[_telegram_node(acme_graph).id])
        )

        _assert_trigger_denied(response)
        register.assert_not_called()

    def test_register_webhook_with_use_passes_the_gate(self, runner_editor_client, acme_graph):
        response = runner_editor_client.post(
            reverse("telegramtriggernode-register-webhook", args=[_telegram_node(acme_graph).id])
        )

        # The node has no bot key: the request reached the action itself.
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert response.data["code"] == "telegram_bot_key_not_configured"

    @pytest.mark.parametrize("client_fixture", ["editor_client", "runner_editor_client"])
    def test_register_webhook_on_another_orgs_node_or_a_missing_id_is_404(
        self, request, beta, mocker, client_fixture
    ):
        client = request.getfixturevalue(client_fixture)
        register = mocker.patch.object(TelegramTriggerService, "register_webhook_explicitly")
        node = _telegram_node(Graph.objects.create(name="trigger-use-beta-flow", org=beta))

        foreign = client.post(reverse("telegramtriggernode-register-webhook", args=[node.id]))
        missing = client.post(reverse("telegramtriggernode-register-webhook", args=[999_999]))

        assert foreign.status_code == status.HTTP_404_NOT_FOUND, foreign.content
        assert missing.status_code == status.HTTP_404_NOT_FOUND, missing.content
        register.assert_not_called()

    def test_schedule_create_update_partial_update_with_use_succeed(
        self, runner_editor_client, acme_graph
    ):
        created = runner_editor_client.post(
            reverse("scheduletriggernode-list"),
            {"graph": acme_graph.id, "node_name": "Daily"},
            format="json",
        )
        assert created.status_code == status.HTTP_201_CREATED, created.content
        detail_url = reverse("scheduletriggernode-detail", args=[created.data["id"]])

        replaced = runner_editor_client.put(
            detail_url, {"graph": acme_graph.id, "node_name": "Nightly"}, format="json"
        )
        patched = runner_editor_client.patch(detail_url, {"node_name": "Weekly"}, format="json")

        assert replaced.status_code == status.HTTP_200_OK, replaced.content
        assert patched.status_code == status.HTTP_200_OK, patched.content
        assert ScheduleTriggerNode.objects.get(pk=created.data["id"]).node_name == "Weekly"

    @pytest.mark.parametrize(TRIGGER_TYPE_ARGS, TRIGGER_TYPES)
    def test_create_with_use_succeeds(
        self,
        runner_editor_client,
        acme_graph,
        model,
        list_key,
        basename,
        make_node,
        make_payload,
    ):
        response = runner_editor_client.post(
            reverse(f"{basename}-list"), make_payload(acme_graph), format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        assert model.objects.filter(graph=acme_graph, node_name="New").exists()

    def test_create_with_a_use_api_key_succeeds(self, custom_role_client, acme, acme_graph):
        client = custom_role_client(
            acme, {ResourceType.FLOWS: EDITOR | Permission.USE}, "create-use-key", via_api_key=True
        )

        response = client.post(
            reverse("scheduletriggernode-list"), _plain_node_payload(acme_graph), format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED, response.content

    def test_use_without_update_still_cannot_edit(self, custom_role_client, acme, acme_graph):
        schedule_node = _schedule_node(acme_graph)
        client = custom_role_client(
            acme, {ResourceType.FLOWS: Permission.READ | Permission.USE}, "trigger-runner"
        )

        response = client.patch(
            reverse("scheduletriggernode-detail", args=[schedule_node.id]),
            {"node_name": "Renamed"},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
        assert response.data["code"] == "permission_denied"

    def test_read_and_delete_need_no_use(self, editor_client, acme_graph):
        schedule_node = _schedule_node(acme_graph)
        detail_url = reverse("scheduletriggernode-detail", args=[schedule_node.id])

        listed = editor_client.get(reverse("scheduletriggernode-list"))
        retrieved = editor_client.get(detail_url)
        deleted = editor_client.delete(detail_url)

        assert listed.status_code == status.HTTP_200_OK, listed.content
        assert retrieved.status_code == status.HTTP_200_OK, retrieved.content
        assert deleted.status_code == status.HTTP_204_NO_CONTENT, deleted.content
        assert not ScheduleTriggerNode.objects.filter(pk=schedule_node.pk).exists()

    def test_superadmin_needs_no_role(self, org_client_as, superadmin, acme, acme_graph):
        response = org_client_as(superadmin, acme).post(
            reverse("scheduletriggernode-list"),
            {"graph": acme_graph.id, "node_name": "Admin schedule"},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED, response.content


# ── per flow: Run on the trigger node's own flow ─────────────────────────────
#
# The custom role "Support" may View and Edit flows by default, without Run. An own
# rule adds Run on the flow "Refund bot"; "Order status" has no rule, so it is
# editable without Run; an own rule with no actions hides "Payroll".

READ, UPDATE, USE = Permission.READ, Permission.UPDATE, Permission.USE
CREATE, EXPORT = Permission.CREATE, Permission.EXPORT
FLOWS = ResourceType.FLOWS.value
WEBHOOKS = ResourceType.WEBHOOKS.value


def _member_client(django_user_model, org, role):
    user = django_user_model.objects.create_user(
        email=f"{role.name.lower()}@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return client_of(user, org)


@pytest.fixture
def flows(acme):
    return SimpleNamespace(
        runnable=Graph.objects.create(name="Refund bot", org=acme),
        editable=Graph.objects.create(name="Order status", org=acme),
        hidden=Graph.objects.create(name="Payroll", org=acme),
    )


@pytest.fixture
def support_client(django_user_model, acme, flows):
    role = make_role(acme, "Support", **{FLOWS: int(READ | UPDATE), WEBHOOKS: int(READ | UPDATE)})
    give_rule(role, flows.runnable, READ | UPDATE | USE)
    give_rule(role, flows.hidden, 0)
    return _member_client(django_user_model, acme, role)


def _denied_run_on(flow):
    return [{"entity_type": "flow", "id": flow.id, "name": flow.name, "action": "use"}]


def _schedule_create(client, flow_id):
    return client.post(
        reverse("scheduletriggernode-list"),
        {"graph": flow_id, "node_name": "Hourly"},
        format="json",
    )


def _attach_to_webhook_trigger(trigger, flow):
    return WebhookTriggerNode.objects.create(
        graph=flow,
        node_name="Incoming",
        webhook_trigger=trigger,
        python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
    )


@pytest.mark.django_db
def test_trigger_node_write_needs_run_on_that_flow(support_client, flows):
    created = _schedule_create(support_client, flows.runnable.id)
    refused = _schedule_create(support_client, flows.editable.id)
    hidden = _schedule_create(support_client, flows.hidden.id)
    missing = _schedule_create(support_client, 999_999)

    assert created.status_code == status.HTTP_201_CREATED, created.content
    _assert_trigger_denied(refused)
    assert refused.json()["denied_entities"] == _denied_run_on(flows.editable)
    assert refused.json()["hidden_denied_count"] == 0
    assert not ScheduleTriggerNode.objects.filter(graph=flows.editable).exists()
    # A hidden flow is answered like a missing one, before any Run refusal.
    assert hidden.status_code == missing.status_code == status.HTTP_400_BAD_REQUEST
    assert hidden.content.decode().replace(str(flows.hidden.id), "<id>") == (
        missing.content.decode().replace("999999", "<id>")
    )


@pytest.mark.django_db
def test_run_on_another_flow_does_not_help(support_client, flows):
    node = _schedule_node(flows.editable)

    patched = support_client.patch(
        reverse("scheduletriggernode-detail", args=[node.id]),
        {"node_name": "Renamed"},
        format="json",
    )
    saved = support_client.post(
        _save_url(flows.editable),
        {
            "save_version": flows.editable.save_version,
            "schedule_trigger_node_list": [_plain_node_payload(flows.editable)],
        },
        format="json",
    )

    _assert_trigger_denied(patched)
    _assert_trigger_denied(saved)
    assert patched.json()["denied_entities"] == _denied_run_on(flows.editable)
    node.refresh_from_db()
    assert node.node_name == "Hourly"
    assert ScheduleTriggerNode.objects.filter(graph=flows.editable).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("other_flow", "expected_status", "named", "hidden_denied_count"),
    [
        pytest.param(None, status.HTTP_200_OK, False, 0, id="run-on-every-flow"),
        pytest.param(
            "editable", status.HTTP_403_FORBIDDEN, True, 0, id="a-visible-flow-without-run"
        ),
        pytest.param("hidden", status.HTTP_403_FORBIDDEN, False, 1, id="a-hidden-flow"),
    ],
)
def test_shared_webhook_edit_needs_run_on_every_flow_using_it(
    support_client, acme, flows, mocker, other_flow, expected_status, named, hidden_denied_count
):
    mocker.patch.object(WebhookTriggerService, "register_webhooks", return_value=True)
    trigger = WebhookTrigger.objects.create(path="shared", org=acme)
    _attach_to_webhook_trigger(trigger, flows.runnable)
    if other_flow is not None:
        _attach_to_webhook_trigger(trigger, getattr(flows, other_flow))

    response = support_client.patch(
        reverse("webhooktrigger-detail", args=[trigger.id]), {"path": "renamed"}, format="json"
    )

    assert response.status_code == expected_status, response.content
    trigger.refresh_from_db()
    if expected_status == status.HTTP_200_OK:
        assert trigger.path == "renamed"
        return
    assert response.data["code"] == TRIGGER_CODE
    assert response.json()["denied_entities"] == (_denied_run_on(flows.editable) if named else [])
    assert response.json()["hidden_denied_count"] == hidden_denied_count
    assert trigger.path == "shared"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("default_actions", "rule_on_source", "expected_status"),
    [
        pytest.param(CREATE | READ, READ | EXPORT | USE, 403, id="run-on-the-source-only"),
        pytest.param(CREATE | READ | USE, READ | EXPORT, 201, id="run-by-default-only"),
    ],
)
def test_copy_of_a_flow_with_triggers_needs_run_by_default(
    django_user_model, acme, default_actions, rule_on_source, expected_status
):
    source = Graph.objects.create(name="Refund bot", org=acme)
    _schedule_node(source)
    role = make_role(acme, "Copier", **{FLOWS: int(default_actions)})
    give_rule(role, source, rule_on_source)

    response = _member_client(django_user_model, acme, role).post(
        reverse("graphs-copy", args=[source.id]), {}, format="json"
    )

    assert response.status_code == expected_status, response.content
    if expected_status == 403:
        assert response.data["code"] == RECREATE_CODE
        assert list(Graph.objects.filter(org=acme)) == [source]


@pytest.mark.django_db
def test_deleting_a_trigger_node_needs_only_edit(support_client, flows):
    node = _schedule_node(flows.editable)

    response = support_client.delete(reverse("scheduletriggernode-detail", args=[node.id]))

    assert response.status_code == status.HTTP_204_NO_CONTENT, response.content
    assert not ScheduleTriggerNode.objects.filter(pk=node.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("default_actions", "rule_on_flow", "expected_status"),
    [
        pytest.param(CREATE | READ | USE, READ, 403, id="run-by-default-only"),
        pytest.param(CREATE | READ, READ | USE, 200, id="run-on-the-flow"),
    ],
)
def test_restore_from_bin_of_a_flow_with_triggers_needs_run_on_it(
    django_user_model, acme, default_actions, rule_on_flow, expected_status
):
    flow = Graph.objects.create(name="Refund bot", org=acme)
    _schedule_node(flow)
    role = make_role(acme, "Restorer", **{FLOWS: int(default_actions)})
    give_rule(role, flow, rule_on_flow)
    flow.delete()

    response = _member_client(django_user_model, acme, role).post(
        reverse("graphs-restore", args=[flow.id]), format="json"
    )

    assert response.status_code == expected_status, response.content
    assert Graph.objects.filter(pk=flow.pk).exists() == (expected_status == 200)
    if expected_status == 403:
        assert response.data["code"] == RECREATE_CODE


@pytest.mark.django_db
def test_a_trigger_node_never_moves_to_a_flow_without_run(support_client, flows):
    node = _schedule_node(flows.runnable)

    response = support_client.patch(
        reverse("scheduletriggernode-detail", args=[node.id]),
        {"graph": flows.editable.id},
        format="json",
    )

    # No node moves to another flow at all, so neither does one into a flow without Run.
    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert response.json()["message"] == "graph: graph cannot be changed"
    node.refresh_from_db()
    assert node.graph_id == flows.runnable.id


# Each request brings the schedule trigger node of `flow` back into `flow` itself.


def _restore_version_into(client, flow):
    version = GraphVersioningService().save_version(graph=flow, name="v1")
    flow.refresh_from_db()
    return client.post(
        reverse("graph-versions-restore", args=[version.id]),
        {"save_version": flow.save_version},
        format="json",
    )


def _import_replacing(client, flow):
    export_data = (
        ExportService(entity_registry)
        .export_entities(
            EntityType.GRAPH, [flow.id], org_id=flow.org_id, policy=UNRESTRICTED_EXPORT_POLICY
        )
        .data
    )
    return client.post(
        reverse("graphs-import-entity"),
        {
            "file": data_to_json_file(data=export_data, filename="flow.json"),
            "preserve_uuids": True,
            "replace_existing": True,
        },
        format="multipart",
    )


def _partial_import_into(client, flow):
    export_data = (
        GraphPartialExportService(entity_registry)
        .export(
            [
                NodeRef(
                    entity_type=EntityType.SCHEDULE_TRIGGER_NODE,
                    node_id=flow.schedule_trigger_node_list.get().id,
                )
            ],
            org_id=flow.org_id,
            policy=UNRESTRICTED_EXPORT_POLICY,
        )
        .data
    )
    return client.post(
        reverse("graphs-partial-import", args=[flow.id]),
        {"file": data_to_json_file(data=export_data, filename="nodes.json")},
        format="multipart",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "send",
    [
        pytest.param(_restore_version_into, id="version-restore"),
        pytest.param(_import_replacing, id="replacing-import"),
        pytest.param(_partial_import_into, id="partial-import"),
    ],
)
@pytest.mark.parametrize(
    ("default_actions", "rule_on_flow", "expected_status"),
    [
        pytest.param(CREATE | READ | UPDATE | USE, READ | UPDATE, 403, id="run-by-default-only"),
        pytest.param(CREATE | READ | UPDATE, READ | UPDATE | USE, 200, id="run-on-the-flow-only"),
    ],
)
def test_trigger_nodes_brought_into_an_existing_flow_need_run_on_it(
    django_user_model, acme, send, default_actions, rule_on_flow, expected_status
):
    flow = Graph.objects.create(name="Refund bot", org=acme)
    _schedule_node(flow)
    role = make_role(acme, "Importer", **{FLOWS: int(default_actions)})
    give_rule(role, flow, rule_on_flow)

    response = send(_member_client(django_user_model, acme, role), flow)

    assert response.status_code == expected_status, response.content
    if expected_status == 403:
        assert response.data["code"] == RECREATE_CODE
        assert list(Graph.objects.filter(org=acme)) == [flow]
        assert ScheduleTriggerNode.objects.filter(graph=flow).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("flows_default", "alpha_id_shown"),
    [
        pytest.param(0, False, id="no-flow-access"),
        pytest.param(int(READ), True, id="views-one-of-two"),
    ],
)
def test_flows_using_a_webhook_trigger_name_every_flow_and_hide_ids_not_viewable(
    django_user_model, acme, mocker, flows_default, alpha_id_shown
):
    mocker.patch.object(WebhookTriggerService, "register_webhooks", return_value=True)
    alpha = Graph.objects.create(name="Alpha", org=acme)
    beta = Graph.objects.create(name="Beta", org=acme)
    trigger = WebhookTrigger.objects.create(path="listed", org=acme)
    _attach_to_webhook_trigger(trigger, alpha)
    _attach_to_webhook_trigger(trigger, beta)
    role = make_role(acme, "Watcher", **{FLOWS: flows_default, WEBHOOKS: int(READ)})
    give_rule(role, beta, 0)

    response = _member_client(django_user_model, acme, role).get(
        reverse("webhooktrigger-flows-using-trigger", args=[trigger.id])
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json() == {
        "flow_count": 2,
        "flows": [
            {"id": alpha.id if alpha_id_shown else None, "name": "Alpha"},
            {"id": None, "name": "Beta"},
        ],
    }
