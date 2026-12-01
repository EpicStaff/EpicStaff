"""Per-item permissions on what hangs under a flow: its nodes, versions, sessions and run paths.

The custom role "Support" may View flows by default. An own rule gives it View, Edit and
Run on the flow "Refund bot"; the flow "Order status" has no rule, so it is view-only;
an own rule with no actions hides the flow "Payroll". A child of a flow follows it:
reading needs View on the flow, any write Edit, and a child of a hidden flow answers
exactly like a missing one.
"""

import re
import uuid
from types import SimpleNamespace

import pytest
from django.utils import timezone

from rbac.access.entity_permissions.errors import EntityPermissionDeniedError
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.exceptions import GraphNotFoundError, SessionNotFoundError
from tables.models import Graph, PythonCode, Secret, Session, WebhookTrigger
from tables.models.flow_assistant_models import FlowAssistant, FlowAssistantConversation
from tables.models.graph_models import (
    AgentNode,
    AgentNodeTask,
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    DecisionTableNode,
    Edge,
    EndNode,
    FileExtractorNode,
    GraphNote,
    GraphSessionMessage,
    GraphVersion,
    KnowledgeNode,
    PythonNode,
    ScheduleTriggerNode,
    StartNode,
    SubGraphNode,
    TaskNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.services.session_access import (
    assert_graph_readable,
    get_accessible_session,
    get_runnable_graph,
)
from tests.entity_permission_fixtures import client_of, give_rule, make_role
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, UPDATE, USE = Permission.READ, Permission.UPDATE, Permission.USE
FLOWS = ResourceType.FLOWS.value
MISSING_ID = 999_999


def _python_code():
    return PythonCode.objects.create(code="def main(**kwargs): return None")


def _agent_node_task(flow):
    agent_node = AgentNode.objects.create(graph=flow, node_name="agent")
    return AgentNodeTask.objects.create(agent_node=agent_node, name="task", order=0)


def _webhook_trigger_node(flow):
    trigger = WebhookTrigger.objects.create(path=f"hook-{flow.id}", org=flow.org)
    return WebhookTriggerNode.objects.create(
        graph=flow, node_name="hook", python_code=_python_code(), webhook_trigger=trigger
    )


# Every node route, with a row of it stored in a flow.
NODE_ROUTES = {
    "pythonnodes": lambda flow: PythonNode.objects.create(
        graph=flow, node_name="code", python_code=_python_code()
    ),
    "file-extractor-nodes": lambda flow: FileExtractorNode.objects.create(
        graph=flow, node_name="extract"
    ),
    "knowledge-nodes": lambda flow: KnowledgeNode.objects.create(graph=flow),
    "audio-transcription-nodes": lambda flow: AudioTranscriptionNode.objects.create(
        graph=flow, node_name="transcribe"
    ),
    "startnodes": lambda flow: StartNode.objects.create(graph=flow),
    "endnodes": lambda flow: EndNode.objects.create(graph=flow, output_map={}),
    "subgraph-nodes": lambda flow: SubGraphNode.objects.create(graph=flow, node_name="sub"),
    "tasknodes": lambda flow: TaskNode.objects.create(graph=flow, node_name="task"),
    "agentnodes": lambda flow: AgentNode.objects.create(graph=flow, node_name="agent"),
    "agentnodetasks": _agent_node_task,
    "edges": lambda flow: Edge.objects.create(graph=flow, start_node_id=1, end_node_id=2),
    "decision-table-node": lambda flow: DecisionTableNode.objects.create(
        graph=flow, node_name="decide"
    ),
    "classification-decision-table-node": lambda flow: (
        ClassificationDecisionTableNode.objects.create(graph=flow, node_name="classify")
    ),
    "webhook-trigger-nodes": _webhook_trigger_node,
    "telegram-trigger-nodes": lambda flow: TelegramTriggerNode.objects.create(
        graph=flow, node_name="telegram"
    ),
    "graph-notes": lambda flow: GraphNote.objects.create(graph=flow, content="note"),
    "schedule-trigger-nodes": lambda flow: ScheduleTriggerNode.objects.create(
        graph=flow, node_name="schedule"
    ),
}


def _session_message(flow):
    session = Session.objects.create(graph=flow, status=Session.SessionStatus.END)
    return GraphSessionMessage.objects.create(
        session=session, created_at=timezone.now(), message_data={}, uuid=uuid.uuid4()
    )


# The node routes and the other rows that follow a flow, for the hidden-is-missing check.
CHILD_ROUTES = {
    **NODE_ROUTES,
    "graph-session-messages": _session_message,
    "graph-versions": lambda flow: GraphVersion.objects.create(graph=flow, name="v1", snapshot={}),
    "sessions": lambda flow: Session.objects.create(graph=flow, status=Session.SessionStatus.END),
}


@pytest.fixture
def flows(acme):
    return SimpleNamespace(
        refund_bot=Graph.objects.create(name="Refund bot", org=acme),
        order_status=Graph.objects.create(name="Order status", org=acme),
        payroll=Graph.objects.create(name="Payroll", org=acme),
    )


@pytest.fixture
def support_user(django_user_model, acme, flows):
    role = make_role(acme, "Support", **{FLOWS: int(READ)})
    give_rule(role, flows.refund_bot, READ | UPDATE | USE)
    give_rule(role, flows.payroll, 0)
    user = django_user_model.objects.create_user(
        email="support@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return user


@pytest.fixture
def support_client(support_user, acme):
    return client_of(support_user, acme)


def denied_update_of(flow):
    return [{"entity_type": "flow", "id": flow.id, "name": flow.name, "action": "update"}]


def without_id(response, sent_id):
    """Status and body of a refusal, without the id the caller sent and the body echoes."""
    return response.status_code, re.sub(rf"\b{sent_id}\b", "<id>", response.content.decode())


# ---- nodes ----


@pytest.mark.django_db
@pytest.mark.parametrize("route", CHILD_ROUTES)
def test_node_of_a_hidden_flow_is_404_on_every_node_endpoint(support_client, flows, route):
    hidden_node = CHILD_ROUTES[route](flows.payroll)
    visible_node = CHILD_ROUTES[route](flows.order_status)

    hidden = support_client.get(f"/api/{route}/{hidden_node.pk}/")
    missing = support_client.get(f"/api/{route}/{MISSING_ID}/")
    listed = support_client.get(f"/api/{route}/", {"limit": 100})

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert listed.status_code == 200, listed.content
    listed_ids = {row["id"] for row in listed.json()["results"]}
    assert visible_node.pk in listed_ids
    assert hidden_node.pk not in listed_ids


def _node_create(route, flow, secret_id=None):
    """The body and stored rows of creating one node of `route` in `flow`; None is a missing flow."""
    if route == "agentnodetasks":
        agent_node = flow and AgentNode.objects.create(graph=flow, node_name="agent")
        body = {"agent_node": agent_node.id if agent_node else MISSING_ID, "name": "task", "order": 0}
        return body, AgentNodeTask.objects.filter(agent_node=agent_node)
    bodies = {
        # A node reference outside the flow: the serializer refuses it only once the
        # flow itself is accepted.
        "edges": ({"start_node_id": 1, "end_node_id": 2, "metadata": {}}, Edge),
        "pythonnodes": (
            {"node_name": "code", "python_code": {"code": "def main(): ...", "entrypoint": "main"}},
            PythonNode,
        ),
        # Behind the secret Use check, which would refuse this code before the parent.
        "pythonnodes+secret": (
            {
                "node_name": "code",
                "python_code": {
                    "code": "def main(): ...",
                    "entrypoint": "main",
                    "secret_ids": [secret_id],
                },
            },
            PythonNode,
        ),
        "decision-table-node": ({"node_name": "decide", "condition_groups": []}, DecisionTableNode),
        "classification-decision-table-node": (
            {"node_name": "classify"},
            ClassificationDecisionTableNode,
        ),
    }
    body, model = bodies[route]
    return {**body, "graph": flow.id if flow else MISSING_ID}, model.objects.filter(graph=flow)


# Each saves through its own path: the mixin's create, a create() of its own, a service,
# and a parent two steps away from the flow.
CREATE_ROUTES = [
    "pythonnodes",
    "decision-table-node",
    "classification-decision-table-node",
    "agentnodetasks",
]


@pytest.mark.django_db
@pytest.mark.parametrize("route", CREATE_ROUTES)
def test_creating_a_node_in_a_view_only_flow_is_403(support_client, flows, route):
    body, stored = _node_create(route, flows.order_status)

    refused = support_client.post(f"/api/{route}/", body, format="json")
    body, stored_in_editable = _node_create(route, flows.refund_bot)
    allowed = support_client.post(f"/api/{route}/", body, format="json")

    assert refused.status_code == 403, refused.content
    assert refused.json()["denied_entities"] == denied_update_of(flows.order_status)
    assert not stored.exists()
    assert allowed.status_code == 201, allowed.content
    assert stored_in_editable.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("route", [*CREATE_ROUTES, "edges", "pythonnodes+secret"])
def test_creating_a_node_in_a_hidden_flow_fails_like_a_foreign_flow(
    support_client, flows, acme, beta, route
):
    foreign_flow = Graph.objects.create(name="Beta flow", org=beta)
    # The role holds no Use on secrets.
    secret = Secret.objects.create(name="API_TOKEN", value="ciphertext", org=acme)
    parent_field = "agent_node" if route == "agentnodetasks" else "graph"
    url = f"/api/{route.split('+')[0]}/"

    def refusal_under(flow):
        body, stored = _node_create(route, flow, secret_id=secret.id)
        response = support_client.post(url, body, format="json")
        assert not stored.exists()
        return without_id(response, body[parent_field])

    hidden = refusal_under(flows.payroll)

    assert hidden[0] == 400, hidden
    assert parent_field in hidden[1]
    assert hidden == refusal_under(foreign_flow) == refusal_under(None)


# ---- running, stopping and following a run ----


@pytest.mark.django_db
def test_run_needs_run_on_that_flow_not_on_the_type(support_user, flows):
    """The role holds Run on the type through "Refund bot"; that opens no other flow."""
    assert get_runnable_graph(support_user, graph_id=flows.refund_bot.id, api_key_org_id=None)

    with pytest.raises(EntityPermissionDeniedError) as refusal:
        get_runnable_graph(support_user, graph_id=flows.order_status.id, api_key_org_id=None)
    with pytest.raises(GraphNotFoundError):
        get_runnable_graph(support_user, graph_id=flows.payroll.id, api_key_org_id=None)

    assert refusal.value.extra_response_data["denied_entities"] == [
        {"entity_type": "flow", "id": flows.order_status.id, "name": "Order status", "action": "use"}
    ]


@pytest.mark.django_db
def test_stop_and_stream_follow_the_sessions_flow(support_client, support_user, flows):
    hidden_run = Session.objects.create(graph=flows.payroll, status=Session.SessionStatus.RUN)
    view_only_run = Session.objects.create(
        graph=flows.order_status, status=Session.SessionStatus.RUN
    )

    stop_hidden = support_client.post(f"/api/sessions/{hidden_run.id}/stop/")
    stop_missing = support_client.post(f"/api/sessions/{MISSING_ID}/stop/")
    stop_view_only = support_client.post(f"/api/sessions/{view_only_run.id}/stop/")

    assert stop_hidden.status_code == 404, stop_hidden.content
    assert stop_hidden.json() == stop_missing.json()
    assert stop_view_only.status_code == 403, stop_view_only.content
    # The stream asks for View on the session's flow.
    assert get_accessible_session(support_user, view_only_run.id, api_key_org_id=None)
    with pytest.raises(SessionNotFoundError):
        get_accessible_session(support_user, hidden_run.id, api_key_org_id=None)


@pytest.mark.django_db
def test_collab_websocket_refuses_a_hidden_flow(support_user, flows):
    assert_graph_readable(support_user, flows.order_status.id, api_key_org_id=None)

    with pytest.raises(GraphNotFoundError):
        assert_graph_readable(support_user, flows.payroll.id, api_key_org_id=None)


@pytest.mark.django_db
def test_session_bulk_delete_with_a_view_only_flow_deletes_nothing(support_client, flows):
    editable_run = Session.objects.create(graph=flows.refund_bot, status=Session.SessionStatus.END)
    view_only_run = Session.objects.create(
        graph=flows.order_status, status=Session.SessionStatus.END
    )

    response = support_client.post(
        "/api/sessions/bulk_delete/", {"ids": [editable_run.id, view_only_run.id]}, format="json"
    )

    assert response.status_code == 403, response.content
    assert response.json()["denied_entities"] == denied_update_of(flows.order_status)
    assert Session.objects.filter(id__in=[editable_run.id, view_only_run.id]).count() == 2


@pytest.mark.django_db
def test_run_python_code_of_a_view_only_flow_is_403(support_client, flows):
    node = NODE_ROUTES["pythonnodes"](flows.order_status)

    response = support_client.post(
        "/api/run-python-code/", {"python_code_id": node.python_code_id}, format="json"
    )

    assert response.status_code == 403, response.content
    assert response.json()["denied_entities"] == denied_update_of(flows.order_status)


# ---- flow assistant ----


@pytest.mark.django_db
def test_flow_assistant_conversation_of_a_hidden_flow_is_404(support_client, support_user, flows):
    assistant = FlowAssistant.objects.create(graph=flows.payroll)
    conversation = FlowAssistantConversation.objects.create(
        flow_assistant=assistant, user=support_user
    )

    hidden = support_client.get(
        f"/api/flow-assistants/{flows.payroll.id}/conversations/{conversation.id}/"
    )
    missing = support_client.get(
        f"/api/flow-assistants/{MISSING_ID}/conversations/{conversation.id}/"
    )

    assert hidden.status_code == 404, hidden.content
    assert without_id(hidden, flows.payroll.id) == without_id(missing, MISSING_ID)


# ---- versions ----


@pytest.mark.django_db
def test_version_restore_needs_edit_on_the_flow(support_client, flows):
    def restore(version_id, flow):
        return support_client.post(
            f"/api/graph-versions/{version_id}/restore/",
            {"save_version": flow.save_version},
            format="json",
        )

    view_only = GraphVersion.objects.create(graph=flows.order_status, name="v1", snapshot={})
    hidden = GraphVersion.objects.create(graph=flows.payroll, name="v1", snapshot={})

    refused = restore(view_only.id, flows.order_status)
    hidden_response = restore(hidden.id, flows.payroll)
    missing_response = restore(MISSING_ID, flows.payroll)

    assert refused.status_code == 403, refused.content
    assert refused.json()["denied_entities"] == denied_update_of(flows.order_status)
    assert hidden_response.status_code == 404, hidden_response.content
    assert hidden_response.json() == missing_response.json()


# ---- sessions ----


@pytest.mark.django_db
def test_sessions_list_omits_sessions_of_hidden_flows(support_client, flows):
    runs = {
        name: Session.objects.create(graph=flow, status=Session.SessionStatus.END)
        for name, flow in vars(flows).items()
    }

    response = support_client.get("/api/sessions/", {"detailed": "false", "limit": 100})

    assert response.status_code == 200, response.content
    assert {row["id"] for row in response.json()["results"]} == {
        runs["refund_bot"].id,
        runs["order_status"].id,
    }
