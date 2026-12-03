"""Contract of the internal endpoint crew calls to start a dispatched subflow."""

import pytest
from django.utils import timezone

from rbac.models import Organization
from tables.models import Edge, EndNode, Graph, StartNode, SubGraphNode
from tables.models.session_models import Session, SessionPrincipal, SessionTrigger
from tables.services.session_manager_service import SessionManagerService
from tables.services.subflow_dispatch_service import MAX_DISPATCHES_PER_TREE
from tables.services.trigger_spec import TriggerSpec
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


def _url(session_id: int) -> str:
    return f"/api/internal/sessions/{session_id}/subflow-dispatch/"


@pytest.fixture
def system_client(api_client, env_api_key):
    raw_key, _ = env_api_key
    api_client.credentials(HTTP_X_API_KEY=raw_key)
    return api_client


@pytest.fixture(autouse=True)
def received_by_crew(monkeypatch):
    monkeypatch.setattr(
        SessionManagerService().redis_service, "publish_session_data", lambda **kwargs: 1
    )


def _flow(org, name: str, *, connected: bool = True) -> Graph:
    flow = Graph.objects.create(name=name, org=org)
    start = StartNode.objects.create(graph=flow, variables={})
    if connected:
        end = EndNode.objects.create(graph=flow, output_map={})
        Edge.objects.create(graph=flow, start_node_id=start.pk, end_node_id=end.pk)
    return flow


@pytest.fixture
def parent(acme):
    session = Session.objects.create(graph=_flow(acme, "Parent"), status=Session.SessionStatus.RUN)
    SessionTrigger.objects.create(session=session, **TriggerSpec.manual().to_fields())
    SessionPrincipal.objects.create(session=session, kind=SessionPrincipal.ActionKind.TRIGGER)
    return session


def _dispatch_node(parent: Session, child: Graph) -> SubGraphNode:
    return SubGraphNode.objects.create(
        graph=parent.graph, subgraph=child, node_name="notify", separate_session=True
    )


@pytest.mark.django_db
def test_system_key_starts_the_child(system_client, acme, parent):
    node = _dispatch_node(parent, _flow(acme, "Child"))

    response = system_client.post(
        _url(parent.id), {"node_id": node.id, "input": {"a": 1}}, format="json"
    )

    assert response.status_code == 201, response.content
    child = Session.objects.get(trigger__triggered_by_session=parent)
    assert response.json() == {"started": True, "session_id": child.id, "error": None}
    assert child.variables["a"] == 1


@pytest.mark.django_db
def test_unauthenticated_call_is_401(api_client, acme, parent):
    node = _dispatch_node(parent, _flow(acme, "Child"))

    response = api_client.post(_url(parent.id), {"node_id": node.id, "input": {}}, format="json")

    assert response.status_code == 401
    assert not Session.objects.filter(trigger__triggered_by_session=parent).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("caller", ["jwt-user", "user-api-key"])
def test_only_the_system_api_key_may_call(request, api_client, acme, parent, caller):
    node = _dispatch_node(parent, _flow(acme, "Child"))
    if caller == "jwt-user":
        client = request.getfixturevalue("auth_client")
    else:
        raw_key, _ = request.getfixturevalue("user_api_key")
        api_client.credentials(HTTP_X_API_KEY=raw_key)
        client = api_client

    response = client.post(_url(parent.id), {"node_id": node.id, "input": {}}, format="json")

    assert response.status_code == 403
    assert not Session.objects.filter(trigger__triggered_by_session=parent).exists()


@pytest.mark.django_db
def test_unknown_session_is_404(system_client, acme, parent):
    node = _dispatch_node(parent, _flow(acme, "Child"))

    response = system_client.post(_url(999_999), {"node_id": node.id, "input": {}}, format="json")

    assert response.status_code == 404
    assert response.json() == {
        "started": False,
        "session_id": None,
        "error": "parent session not found",
    }


@pytest.mark.django_db
def test_cross_org_child_is_404(system_client, beta, parent):
    node = _dispatch_node(parent, _flow(beta, "Foreign"))

    response = system_client.post(_url(parent.id), {"node_id": node.id, "input": {}}, format="json")

    assert response.status_code == 404
    assert response.json() == {"started": False, "session_id": None, "error": "subflow not found"}
    assert not Session.objects.filter(graph=node.subgraph).exists()


@pytest.mark.django_db
def test_inactive_parent_is_409(system_client, acme, parent):
    node = _dispatch_node(parent, _flow(acme, "Child"))
    Session.objects.filter(pk=parent.pk).update(status=Session.SessionStatus.STOP)

    response = system_client.post(_url(parent.id), {"node_id": node.id, "input": {}}, format="json")

    assert response.status_code == 409
    assert response.json()["error"] == "parent session is not running"


@pytest.mark.django_db
def test_limit_is_409(system_client, acme, parent):
    node = _dispatch_node(parent, _flow(acme, "Child"))
    earlier = Session.objects.bulk_create(
        Session(graph=parent.graph, status=Session.SessionStatus.END, status_updated_at=timezone.now())
        for _ in range(MAX_DISPATCHES_PER_TREE)
    )
    SessionTrigger.objects.bulk_create(
        SessionTrigger(session=session, **TriggerSpec.dispatched_by_flow(parent.pk, parent.pk).to_fields())
        for session in earlier
    )

    response = system_client.post(_url(parent.id), {"node_id": node.id, "input": {}}, format="json")

    assert response.status_code == 409
    assert response.json() == {
        "started": False,
        "session_id": None,
        "error": "dispatch limit reached",
    }


@pytest.mark.django_db
def test_refused_run_is_503(system_client, acme, parent):
    node = _dispatch_node(parent, _flow(acme, "Child"))
    Organization.objects.filter(pk=acme.pk).update(is_active=False)

    response = system_client.post(_url(parent.id), {"node_id": node.id, "input": {}}, format="json")

    assert response.status_code == 503
    assert response.json() == {
        "started": False,
        "session_id": None,
        "error": "subflow run was refused",
    }


@pytest.mark.django_db
def test_child_that_fails_to_start_is_400_with_its_session(system_client, acme, parent):
    unconnected = _flow(acme, "Unconnected", connected=False)
    node = _dispatch_node(parent, unconnected)

    response = system_client.post(_url(parent.id), {"node_id": node.id, "input": {}}, format="json")

    assert response.status_code == 400
    assert response.json() == {
        "started": False,
        "session_id": Session.objects.get(graph=unconnected).id,
        "error": "subflow has no node connected to its start",
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "body",
    [{}, {"node_id": "x", "input": {}}, {"node_id": 1}, {"node_id": 1, "input": [1]}],
)
def test_malformed_body_is_400(system_client, parent, body):
    response = system_client.post(_url(parent.id), body, format="json")

    assert response.status_code == 400
    assert response.json() == {
        "started": False,
        "session_id": None,
        "error": "invalid dispatch request",
    }
