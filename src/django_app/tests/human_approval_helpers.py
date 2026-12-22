"""Build flows with a Human approval node and drive them through the HTTP contract.

Every step goes through an endpoint (flow save, pause, decide), so the tests that use
these helpers read the feature the way the editor, crew and the Approvals page do.
"""

import base64
import json

import httpx
from django.conf import settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from rbac.models import OrganizationUser
from tables.models import Edge, Graph, PythonCode, PythonNode, Session, SessionCallback, StartNode
from tables.services.secrets import secret_encryption
from tables.services.session_callbacks.sender import SessionCallbackSender

CHECKPOINT = base64.b64encode(b"checkpoint tuples written by crew").decode()
CHECKPOINT_FORMAT = "langgraph-jsonplus/1"
LANGGRAPH_VERSION = "1.2.11"
ENVELOPE = {"tokens_used": 120, "remembered_outputs": ["summary"]}
MESSAGE = "Approve the refund of 40 EUR?"
OPTIONS = ["Refund in full", "Partial refund", "Store credit"]


def choices_form(
    allow_multiple: bool = False, options: list[str] = OPTIONS, allow_other: bool = False
) -> dict:
    """The node fields of a Choices form offering `options`, and "Other" when `allow_other`."""
    return {
        "response_type": "choices",
        "choices": list(options),
        "allow_multiple_choices": allow_multiple,
        "allow_other_answer": allow_other,
    }


TEXT_FORM = {"response_type": "text"}


def org_client(user, org) -> APIClient:
    """A client acting as `user` with `org` as the active organization."""
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


def api_key_client(raw_key: str) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)
    return client


def add_member(django_user_model, org, role, email: str, display_name: str):
    """Return a user with `display_name` who is a member of `org` with `role`."""
    user = django_user_model.objects.filter(email=email).first()
    if user is None:
        user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
        user.display_name = display_name
        user.save(update_fields=["display_name"])
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


def python_node(graph: Graph, name: str, number: int) -> PythonNode:
    return PythonNode.objects.create(
        graph=graph,
        node_name=name,
        node_number=number,
        python_code=PythonCode.objects.create(code="def main(): return 1"),
    )


def flow_with_start(org, name: str) -> tuple[Graph, StartNode]:
    graph = Graph.objects.create(name=name, org=org)
    return graph, StartNode.objects.create(graph=graph, variables={})


def connect(graph: Graph, start_id: int, end_id: int) -> Edge:
    return Edge.objects.create(graph=graph, start_node_id=start_id, end_node_id=end_id)


def save_flow(client: APIClient, graph: Graph, **payload):
    graph.refresh_from_db()
    return client.post(
        reverse("graphs-save-flow", args=[graph.id]),
        {"save_version": graph.save_version, **payload},
        format="json",
    )


def human_node_payload(graph: Graph, **fields) -> dict:
    return {
        "graph": graph.id,
        "node_name": "Refund approval",
        "message": MESSAGE,
        "input_map": {},
        "output_variable_path": "variables.approval",
        "approver_user_ids": [],
        **fields,
    }


def stored_human_nodes(client: APIClient, graph: Graph) -> list[dict]:
    response = client.get(f"/api/graphs/{graph.id}/")
    assert response.status_code == 200, response.content
    return response.data["human_approval_node_list"]


def add_human_node(client: APIClient, graph: Graph, **fields) -> dict:
    """Save a Human approval node into `graph` and return it as the graph GET shows it."""
    node = human_node_payload(graph, **fields)
    response = save_flow(client, graph, human_approval_node_list=[node])
    assert response.status_code == 200, response.content
    return next(
        stored
        for stored in stored_human_nodes(client, graph)
        if stored["node_name"] == node["node_name"]
    )


def pause_body(node_id: int, **overrides) -> dict:
    return {
        "interrupt_id": "interrupt-1",
        "node_id": node_id,
        "message": MESSAGE,
        "checkpoint": CHECKPOINT,
        "checkpoint_format": CHECKPOINT_FORMAT,
        "langgraph_version": LANGGRAPH_VERSION,
        "envelope": ENVELOPE,
        **overrides,
    }


def pause(client: APIClient, session_id: int, node_id: int, **overrides):
    return client.post(
        f"/api/internal/sessions/{session_id}/pause/",
        pause_body(node_id, **overrides),
        format="json",
    )


def running_session(graph: Graph, **fields) -> Session:
    return Session.objects.create(
        graph=graph, status=Session.SessionStatus.RUN, variables={"order": 7}, **fields
    )


def approval_flow(org, editor_user, name: str, approvers: list) -> tuple[Graph, dict]:
    """A runnable flow whose Start leads to a Human approval node listing `approvers`."""
    graph, start = flow_with_start(org, name)
    node = add_human_node(
        org_client(editor_user, org), graph, approver_user_ids=[user.id for user in approvers]
    )
    connect(graph, start.id, node["id"])
    return graph, node


def waiting_session(system_client: APIClient, graph: Graph, node: dict) -> Session:
    """A session of `graph` that crew paused at `node`."""
    session = running_session(graph)
    response = pause(system_client, session.id, node["id"])
    assert response.status_code == 201, response.content
    return session


def request_id_of(client: APIClient, session: Session) -> int:
    """The id of the approval request `session` waits on, as the caller's list shows it."""
    response = list_requests(client)
    assert response.status_code == 200, response.content
    return next(row["id"] for row in response.data["results"] if row["session_id"] == session.id)


def decide(client: APIClient, request_id: int, decision: str, comment: str | None = None):
    body = {"decision": decision}
    if comment is not None:
        body["comment"] = comment
    return client.post(f"/api/approval-requests/{request_id}/decide/", body, format="json")


def answer(client: APIClient, request_id: int, body: dict):
    """Send `body` as it is to the decide endpoint, as the Approvals page sends a form's answer."""
    return client.post(f"/api/approval-requests/{request_id}/decide/", body, format="json")


def list_requests(client: APIClient, status: str | None = None, **params):
    """The Approvals list; `params` (search, response_type, order, limit, ...) go as they are."""
    if status is not None:
        params["status"] = status
    return client.get("/api/approval-requests/", params)


def error_items(body: dict) -> list[dict]:
    """The `errors` items of an error answer: `{code, detail, attr, context}` each."""
    return body["errors"]


def published_on(redis_client_mock, channel: str) -> list[dict]:
    """Every message the code published on `channel` through the mocked Redis client."""
    return [
        json.loads(call.args[1])
        for call in redis_client_mock.publish.call_args_list
        if call.args[0] == channel
    ]


def published_session_payloads(redis_client_mock) -> list[dict]:
    """The `SessionData` payloads published to crew on the session schema channel."""
    return published_on(redis_client_mock, settings.SESSION_SCHEMA_CHANNEL)


# --- The chat's session callback -------------------------------------------------------------

CHAT_CALLBACK_URL = "http://chat:8200/chat/internal/v1/session-callbacks/0b6f8f8e-0d55-4b4c-9a59-2f6f0c6c1d11"
CHAT_CALLBACK_SECRET = "c" * 43


def register_chat_callback(session: Session, **fields) -> SessionCallback:
    """The callback the chat registers when it starts `session`: `registered`, with its secret."""
    values = {
        "url": CHAT_CALLBACK_URL,
        "encrypted_secret": secret_encryption.encrypt(text=CHAT_CALLBACK_SECRET).encryptedtext,
        **fields,
    }
    return SessionCallback.objects.create(session=session, **values)


def notice_of(callback: SessionCallback):
    """The callback's "session paused" notice, read fresh from the database."""
    return SessionCallback.objects.get(pk=callback.pk).notice


def send_due_callbacks(now=None, status_code: int = 200) -> list:
    """Run one pass of the callback sender; the chat answers `status_code`.

    Returns:
        The requests POSTed in this pass.
    """
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(status_code)

    SessionCallbackSender(transport=httpx.MockTransport(handle)).send_due(now or timezone.now())
    return requests
