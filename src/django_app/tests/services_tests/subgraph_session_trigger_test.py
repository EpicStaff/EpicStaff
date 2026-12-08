"""Inline subflow sessions built from a finished run record who started them and who acted."""

from uuid import uuid4

import fakeredis
import pytest
from django.utils import timezone

from tables.models.graph_models import Graph, GraphSessionMessage
from tables.models.session_models import Session, SessionPrincipal, SessionTrigger
from tables.services.graph_message_store import GraphMessageStore


def _create_subgraph_message(session, message_type, subgraph_execution_id, **extra):
    return GraphSessionMessage.objects.create(
        session=session,
        created_at=timezone.now(),
        message_data={
            "message_type": message_type,
            "subgraph_execution_id": subgraph_execution_id,
            **extra,
        },
        uuid=uuid4(),
    )


def _finished_root_with_subflow_runs(org, child_names, **principal_fields):
    root_session = Session.objects.create(
        graph=Graph.objects.create(name="root", org=org),
        status=Session.SessionStatus.END,
        variables={},
    )
    SessionPrincipal.objects.create(session=root_session, **principal_fields)
    for child_name in child_names:
        child_graph = Graph.objects.create(name=child_name, org=org)
        _create_subgraph_message(
            root_session,
            "subgraph_start",
            f"exec-{child_name}",
            subgraph_id=child_graph.id,
            input={},
            subgraph_execution_ids=[],
        )
        _create_subgraph_message(root_session, "subgraph_finish", f"exec-{child_name}", output={})
    return root_session


@pytest.mark.django_db
def test_every_subflow_session_gets_a_parent_flow_trigger_and_the_root_user(
    default_org, regular_user
):
    root_session = _finished_root_with_subflow_runs(
        default_org,
        ["child_a", "child_b"],
        kind=SessionPrincipal.ActionKind.USER,
        user=regular_user,
        email=regular_user.email,
    )

    GraphMessageStore(fakeredis.FakeRedis()).create_subgraph_sessions(root_session.id)

    children = Session.objects.filter(parent_session=root_session).order_by("graph__name")
    assert [
        (
            child.graph.name,
            child.trigger.trigger_type,
            child.trigger.triggered_by_session_id,
            child.principal.kind,
            child.principal.user_id,
            child.principal.email,
            child.principal.api_key_id,
        )
        for child in children
    ] == [
        (name, SessionTrigger.TriggerType.PARENT_FLOW, root_session.id, "user", regular_user.id, regular_user.email, None)
        for name in ["child_a", "child_b"]
    ]


@pytest.mark.django_db
def test_subflow_session_of_an_automated_run_names_no_user(default_org):
    root_session = _finished_root_with_subflow_runs(
        default_org, ["child"], kind=SessionPrincipal.ActionKind.TRIGGER
    )

    GraphMessageStore(fakeredis.FakeRedis()).create_subgraph_sessions(root_session.id)

    principal = Session.objects.get(parent_session=root_session).principal
    assert (principal.kind, principal.user_id, principal.api_key_id, principal.email) == (
        SessionPrincipal.ActionKind.TRIGGER,
        None,
        None,
        None,
    )
