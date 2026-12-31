"""POST /api/run-session/test/ — test-run a flow from a webhook or Telegram trigger node."""

import json

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, PythonCode, WebhookTrigger
from tables.models.graph_models import (
    GraphOrganization,
    PythonNode,
    StartNode,
    TelegramTriggerNode,
    TelegramTriggerNodeField,
    WebhookTriggerNode,
)
from tables.models.session_models import Session, SessionPrincipal, SessionTrigger
from tables.services.secrets import secret_service
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.error_envelope import details_by_attr, error_codes

URL = reverse("run-session-test")
WEBHOOK_PAYLOAD = {"order_id": 42, "items": [{"sku": "A-1"}]}
STORED_TEST_PAYLOAD_MARKER = "stored-designer-sample"
NON_ASCII_PAYLOAD = {"text": "привіт 🙂"}
MALFORMED_BODY = {"node_type": "webhook-trigger", "payload": [1, 2]}


@pytest.fixture
def acme_graph(acme, org_storage):
    # Webhook-trigger code always uses storage, so a run of it mints a storage account.
    org_storage(acme)
    return Graph.objects.create(name="test-run-flow", org=acme)


@pytest.fixture
def webhook_node(acme, acme_graph):
    trigger = WebhookTrigger.objects.create(path="test-run-path", org=acme)
    return WebhookTriggerNode.objects.create(
        graph=acme_graph,
        node_name="Incoming order",
        node_number=3,
        webhook_trigger=trigger,
        python_code=PythonCode.objects.create(code="def main(trigger_payload, **kwargs): ..."),
        test_payload={"marker": STORED_TEST_PAYLOAD_MARKER},
    )


@pytest.fixture
def telegram_node(acme_graph, mock_telegram_service):
    node = TelegramTriggerNode.objects.create(
        graph=acme_graph, node_name="Bot message", node_number=2
    )
    for parent, field_name in (("message", "text"), ("message", "chat"), ("callback_query", "data")):
        TelegramTriggerNodeField.objects.create(
            telegram_trigger_node=node,
            parent=parent,
            field_name=field_name,
            variable_path=f"variables.{parent}_{field_name}",
        )
    return node


@pytest.fixture
def acme_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


def _body(node, node_type, payload, graph_id=None):
    return {
        "graph_id": graph_id if graph_id is not None else node.graph_id,
        "node_type": node_type,
        "node_id": node.id,
        "payload": payload,
    }


def _published_session_data(redis_client_mock) -> dict:
    published_json = redis_client_mock.publish.call_args.args[1]
    return json.loads(published_json)


@pytest.mark.django_db
class TestWebhookTriggerTestRun:
    def test_starts_session_at_the_node_with_the_payload(
        self,
        acme_client,
        admin_acme,
        webhook_node,
        redis_client_mock,
        django_capture_on_commit_callbacks,
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = acme_client.post(
                URL, _body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD), format="json"
            )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        session = Session.objects.get(pk=response.data["session_id"])
        assert session.graph_id == webhook_node.graph_id
        assert session.entrypoint == f"Incoming order #3 #{webhook_node.id}"
        assert session.variables["trigger_payload"] == WEBHOOK_PAYLOAD

        trigger = session.trigger
        assert trigger.trigger_type == SessionTrigger.TriggerType.WEBHOOK
        assert trigger.webhook_trigger_node_id == webhook_node.id
        assert trigger.node_name == "Incoming order #3"
        assert trigger.extra == {
            "path": "test-run-path",
            "config_id": None,
            SessionTrigger.TEST_RUN_EXTRA_KEY: True,
        }
        assert trigger.is_test_run is True
        # The crew runtime enters the graph by this key, so it must name the trigger node.
        published = _published_session_data(redis_client_mock)
        [trigger_node_data] = published["graph"]["webhook_trigger_node_data_list"]
        assert published["graph"]["entrypoint"] == trigger_node_data["node_name"]
        assert trigger_node_data["node_name"] == session.entrypoint

        principal = session.principal
        assert principal.kind == SessionPrincipal.ActionKind.USER
        assert principal.user_id == admin_acme.id

    def test_payload_sets_org_persistent_path_declared_under_its_key(
        self, acme_client, acme_graph, webhook_node, redis_client_mock
    ):
        StartNode.objects.create(
            graph=acme_graph,
            variables={
                "variables": {"trigger_payload": {"order_id": 0}},
                "persistent_variables": {
                    "organization": ["trigger_payload.order_id"],
                    "user": [],
                },
            },
        )
        GraphOrganization.objects.create(
            graph=acme_graph, persistent_variables={"trigger_payload": {"order_id": 1}}
        )
        acme_graph.enable_persistent_variables = True
        acme_graph.save(update_fields=["enable_persistent_variables"])

        response = acme_client.post(
            URL, _body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD), format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        session = Session.objects.get(pk=response.data["session_id"])
        assert session.variables["trigger_payload"] == WEBHOOK_PAYLOAD

    def test_user_api_key_caller_is_recorded_as_api_key_principal(
        self, acme, admin_acme, issue_api_key, webhook_node, redis_client_mock
    ):
        # The key acts as its owner; an Org Admin holds the FLOWS.UPDATE the run needs.
        raw_key, api_key = issue_api_key(user=admin_acme)
        client = APIClient()
        client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(acme.id))

        response = client.post(
            URL, _body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD), format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        session = Session.objects.get(pk=response.data["session_id"])
        assert session.trigger.is_test_run is True
        principal = session.principal
        assert principal.kind == SessionPrincipal.ActionKind.API_KEY_USER
        assert principal.api_key_id == api_key.id
        assert principal.user_id == admin_acme.id

    def test_published_session_data_carries_payload_but_never_the_stored_test_payload(
        self,
        acme_client,
        webhook_node,
        redis_client_mock,
        django_capture_on_commit_callbacks,
    ):
        with django_capture_on_commit_callbacks(execute=True):
            response = acme_client.post(
                URL, _body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD), format="json"
            )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        published = _published_session_data(redis_client_mock)
        assert published["initial_state"]["trigger_payload"] == WEBHOOK_PAYLOAD
        trigger_node_data = published["graph"]["webhook_trigger_node_data_list"]
        assert len(trigger_node_data) == 1
        assert "test_payload" not in trigger_node_data[0]
        assert STORED_TEST_PAYLOAD_MARKER not in json.dumps(published)

    def test_node_without_selected_webhook_trigger_runs_with_null_path(
        self, acme_client, webhook_node, redis_client_mock
    ):
        webhook_node.webhook_trigger = None
        webhook_node.save()

        response = acme_client.post(
            URL, _body(webhook_node, "webhook-trigger", {}), format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        trigger = Session.objects.get(pk=response.data["session_id"]).trigger
        assert trigger.extra["path"] is None
        assert trigger.extra[SessionTrigger.TEST_RUN_EXTRA_KEY] is True

    def test_shared_webhook_trigger_starts_only_the_tested_node(
        self, acme, acme_client, acme_graph, webhook_node, redis_client_mock
    ):
        # A real delivery to a shared path fans out to every node on it; a test
        # run must start exactly the node the designer clicked.
        other_graph = Graph.objects.create(name="other-flow-same-trigger", org=acme)
        for graph, node_name in ((acme_graph, "Sibling"), (other_graph, "Other flow")):
            WebhookTriggerNode.objects.create(
                graph=graph,
                node_name=node_name,
                webhook_trigger=webhook_node.webhook_trigger,
                python_code=PythonCode.objects.create(
                    code="def main(trigger_payload, **kwargs): ..."
                ),
            )
        sessions_before = Session.objects.count()

        response = acme_client.post(
            URL, _body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD), format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        assert Session.objects.count() - sessions_before == 1
        session = Session.objects.get(pk=response.data["session_id"])
        assert session.graph_id == acme_graph.id
        assert session.trigger.webhook_trigger_node_id == webhook_node.id


@pytest.mark.django_db
class TestTriggerTestRunThatFailsToStart:
    def test_failed_start_returns_400_and_keeps_an_error_test_run_session(
        self, acme, acme_client, acme_graph, webhook_node, redis_client_mock
    ):
        # A python node reading a secret it did not declare makes run_session
        # abort after the Session row exists.
        secret_service.create(text="sk-test-run", org=acme, name="TEST_RUN_KEY")
        PythonNode.objects.create(
            graph=acme_graph,
            node_name="Reads undeclared secret",
            python_code=PythonCode.objects.create(
                code='def main(**kwargs):\n    return get_secret("TEST_RUN_KEY")\n'
            ),
        )

        response = acme_client.post(
            URL, _body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD), format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert error_codes(response.data) == ["undeclared_secret"]
        redis_client_mock.publish.assert_not_called()

        session = Session.objects.get(graph=acme_graph)
        assert session.status == Session.SessionStatus.ERROR
        assert session.trigger.is_test_run is True
        assert session.trigger.webhook_trigger_node_id == webhook_node.id


@pytest.mark.django_db
class TestTriggerTestRunAccess:
    @pytest.mark.parametrize(
        "permissions, via_api_key, expected_status",
        [
            # Every action needs View: without it the flow is hidden.
            pytest.param(Permission.READ | Permission.UPDATE | Permission.USE, False, 201, id="update-and-use"),
            pytest.param(Permission.READ | Permission.UPDATE, False, 403, id="update-without-use"),
            pytest.param(Permission.READ | Permission.USE, True, 403, id="use-without-update-api-key"),
            pytest.param(Permission.READ, False, 403, id="read-only"),
        ],
    )
    def test_running_needs_update_and_use_on_flows(
        self, custom_role_client, acme, webhook_node, redis_client_mock, permissions,
        via_api_key, expected_status,
    ):
        client = custom_role_client(
            acme, {ResourceType.FLOWS: permissions}, "flows-test-runner", via_api_key=via_api_key
        )

        response = client.post(
            URL, _body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD), format="json"
        )

        assert response.status_code == expected_status, response.content
        assert Session.objects.exists() is (expected_status == 201)
        if expected_status == 403:
            assert error_codes(response.data) == ["permission_denied"]
            redis_client_mock.publish.assert_not_called()

    def test_403_does_not_reveal_whether_the_node_exists_or_the_body_is_valid(
        self, custom_role_client, acme, beta, webhook_node, redis_client_mock
    ):
        reader = custom_role_client(acme, {ResourceType.FLOWS: Permission.READ}, "flows-reader")
        beta_graph = Graph.objects.create(name="beta-test-run-flow", org=beta)
        beta_node = WebhookTriggerNode.objects.create(
            graph=beta_graph,
            node_name="Beta order",
            python_code=PythonCode.objects.create(code="def main(trigger_payload, **kwargs): ..."),
        )
        missing_node_body = {
            **_body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD),
            "node_id": beta_node.id + 1000,
        }

        responses = [
            reader.post(URL, body, format="json")
            for body in (
                _body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD),
                _body(beta_node, "webhook-trigger", WEBHOOK_PAYLOAD),
                missing_node_body,
                MALFORMED_BODY,
            )
        ]

        assert [response.status_code for response in responses] == [
            status.HTTP_403_FORBIDDEN
        ] * 4
        assert all(response.data == responses[0].data for response in responses)
        assert not Session.objects.exists()

    @pytest.mark.parametrize(
        "case", ["other-org", "other-graph", "other-node-type", "soft-deleted"]
    )
    def test_node_the_caller_cannot_reach_is_404(
        self, case, custom_role_client, acme, beta, acme_client, webhook_node, redis_client_mock
    ):
        client = acme_client
        body = _body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD)
        if case == "other-org":
            client = custom_role_client(
                beta,
                {ResourceType.FLOWS: Permission.READ | Permission.UPDATE | Permission.USE},
                "beta-flows-runner",
            )
        elif case == "other-graph":
            other_graph = Graph.objects.create(name="other-flow", org=acme)
            body = _body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD, graph_id=other_graph.id)
        elif case == "other-node-type":
            body = _body(webhook_node, "telegram-trigger", {})
        else:
            WebhookTriggerNode.all_objects.filter(pk=webhook_node.pk).update(
                active=False, soft_deleted_at=timezone.now()
            )

        response = client.post(URL, body, format="json")

        assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
        assert not Session.objects.exists()


@pytest.mark.django_db
class TestTriggerTestRunRequestValidation:
    @pytest.mark.parametrize(
        "payload",
        [
            pytest.param([1, 2], id="list"),
            pytest.param("text", id="string"),
            pytest.param({"text": "a\x00b"}, id="nul-in-value"),
            pytest.param({"nested": {"key\x00": 1}}, id="nul-in-nested-key"),
            pytest.param({"items": [{"deep": "\x00"}]}, id="nul-in-list"),
            pytest.param({"text": "\\\x00"}, id="backslash-then-nul"),
        ],
    )
    def test_payload_jsonb_cannot_store_or_not_an_object_is_400(
        self, acme_client, webhook_node, redis_client_mock, payload
    ):
        response = acme_client.post(
            URL, _body(webhook_node, "webhook-trigger", payload), format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert error_codes(response.data) == ["invalid"]
        assert list(details_by_attr(response.data)) == ["payload"]
        assert not Session.objects.exists()

    def test_unpaired_surrogate_is_400_not_a_server_error(
        self, acme_client, webhook_node, redis_client_mock
    ):
        raw_body = json.dumps(_body(webhook_node, "webhook-trigger", {"text": "\ud800"}))

        response = acme_client.post(URL, raw_body, content_type="application/json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert not Session.objects.exists()

    def test_literal_backslash_u0000_text_is_not_mistaken_for_nul(
        self, acme_client, webhook_node, redis_client_mock
    ):
        payload = {"escaped": "\\u0000", "double_backslash": "\\\\u0000"}

        response = acme_client.post(
            URL, _body(webhook_node, "webhook-trigger", payload), format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        session = Session.objects.get(pk=response.data["session_id"])
        assert session.variables["trigger_payload"] == payload

    @pytest.mark.parametrize(
        "cap_below_size, expected_status",
        [(0, status.HTTP_201_CREATED), (1, status.HTTP_400_BAD_REQUEST)],
        ids=["at-the-cap", "one-byte-over"],
    )
    def test_size_cap_counts_compact_utf8_bytes(
        self, acme_client, webhook_node, redis_client_mock, monkeypatch, cap_below_size,
        expected_status,
    ):
        # {"text":"привіт 🙂"} is 28 bytes of compact UTF-8 and 60 with ASCII escapes.
        monkeypatch.setattr(
            "tables.validators.trigger_payload_validator.MAX_TRIGGER_PAYLOAD_BYTES",
            28 - cap_below_size,
        )

        response = acme_client.post(
            URL, _body(webhook_node, "webhook-trigger", NON_ASCII_PAYLOAD), format="json"
        )

        assert response.status_code == expected_status, response.content
        assert Session.objects.exists() is (expected_status == status.HTTP_201_CREATED)


@pytest.mark.django_db
class TestTelegramTriggerTestRun:
    def test_starts_session_with_telegram_payload_and_chat_id(
        self,
        acme_client,
        telegram_node,
        redis_client_mock,
        django_capture_on_commit_callbacks,
    ):
        # A real Telegram update carries update_id beside the picked fields; it is kept.
        payload = {"update_id": 123456789, "message": {"text": "hello", "chat": {"id": 1001}}}

        with django_capture_on_commit_callbacks(execute=True):
            response = acme_client.post(
                URL, _body(telegram_node, "telegram-trigger", payload), format="json"
            )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        session = Session.objects.get(pk=response.data["session_id"])
        assert session.entrypoint == f"Bot message #2 #{telegram_node.id}"
        assert session.variables["telegram_payload"] == payload
        trigger = session.trigger
        assert trigger.trigger_type == SessionTrigger.TriggerType.TELEGRAM
        assert trigger.telegram_trigger_node_id == telegram_node.id
        assert trigger.extra == {"chat_id": 1001, SessionTrigger.TEST_RUN_EXTRA_KEY: True}
        assert trigger.node_name == "Bot message #2"
        published = _published_session_data(redis_client_mock)
        assert published["initial_state"]["telegram_payload"] == payload
        # The crew runtime enters the graph by this key, so it must name the trigger node.
        [trigger_node_data] = published["graph"]["telegram_trigger_node_data_list"]
        assert published["graph"]["entrypoint"] == trigger_node_data["node_name"]
        assert trigger_node_data["node_name"] == session.entrypoint

    @pytest.mark.parametrize(
        "payload",
        [{}, {"message": {"text": "only text"}}],
        ids=["empty", "omitted-picked-fields"],
    )
    def test_payloads_within_the_selected_fields_run(
        self, acme_client, telegram_node, redis_client_mock, payload
    ):
        response = acme_client.post(
            URL, _body(telegram_node, "telegram-trigger", payload), format="json"
        )

        assert response.status_code == status.HTTP_201_CREATED, response.content
        trigger = Session.objects.get(pk=response.data["session_id"]).trigger
        assert trigger.is_test_run is True

    def test_payload_outside_the_selected_fields_is_400_and_creates_no_session(
        self, acme_client, telegram_node, redis_client_mock
    ):
        payload = {"message": {"photo": []}, "edited_message": {"text": "x"}}

        response = acme_client.post(
            URL, _body(telegram_node, "telegram-trigger", payload), format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert set(error_codes(response.data)) == {"test_run_payload_invalid"}
        assert not Session.objects.exists()
        redis_client_mock.publish.assert_not_called()


@pytest.mark.django_db
class TestIsTestRunInSessionResponses:
    @pytest.fixture
    def session_ids_test_run_and_manual(self, acme_client, webhook_node, redis_client_mock):
        response = acme_client.post(
            URL, _body(webhook_node, "webhook-trigger", WEBHOOK_PAYLOAD), format="json"
        )
        assert response.status_code == status.HTTP_201_CREATED, response.content
        manual_session = SessionManagerService().create_session(
            webhook_node.graph,
            start_node=StartNode.objects.filter(graph=webhook_node.graph).first(),
            trigger=TriggerSpec.manual(),
        )
        return response.data["session_id"], manual_session.pk

    @pytest.mark.parametrize("detailed", ["true", "false"])
    def test_list_reports_is_test_run(self, acme_client, session_ids_test_run_and_manual, detailed):
        test_run_session_id, manual_session_id = session_ids_test_run_and_manual

        response = acme_client.get(reverse("session-list"), {"detailed": detailed})

        assert response.status_code == status.HTTP_200_OK, response.content
        is_test_run_by_session = {
            row["id"]: row["trigger"]["is_test_run"] for row in response.data["results"]
        }
        assert is_test_run_by_session == {test_run_session_id: True, manual_session_id: False}
        assert all("extra" not in row["trigger"] for row in response.data["results"])

    def test_detail_reports_is_test_run(self, acme_client, session_ids_test_run_and_manual):
        test_run_session_id, manual_session_id = session_ids_test_run_and_manual

        test_run_response = acme_client.get(reverse("session-detail", args=[test_run_session_id]))
        manual_response = acme_client.get(reverse("session-detail", args=[manual_session_id]))

        assert test_run_response.status_code == status.HTTP_200_OK, test_run_response.content
        assert test_run_response.data["trigger"]["is_test_run"] is True
        assert manual_response.data["trigger"]["is_test_run"] is False
