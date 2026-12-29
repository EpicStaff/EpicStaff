"""The session payload names who started the session, so crew can stamp it on every audit event."""

import pytest

from tables.models import Graph, PythonCode, Session
from tables.models.graph_models import Edge, PythonNode, StartNode
from tables.models.session_models import SessionPrincipal
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


def _started_session(org, user, trigger=None, graph_name="initiator-graph"):
    graph = Graph.objects.create(name=graph_name, org=org)
    start_node = StartNode.objects.create(graph=graph, variables={"variables": {}})
    python_node = PythonNode.objects.create(
        graph=graph,
        python_code=PythonCode.objects.create(
            code="def main(**kwargs):\n    return 1\n", entrypoint="main"
        ),
        node_name="python",
    )
    Edge.objects.create(graph=graph, start_node_id=start_node.pk, end_node_id=python_node.pk)
    session = SessionManagerService().create_session(
        graph=graph,
        start_node=start_node,
        variables={},
        trigger=trigger or TriggerSpec.manual(),
        user=user,
    )
    return session, start_node


@pytest.mark.django_db
@pytest.mark.parametrize("is_resume", [False, True])
def test_session_data_names_the_user_who_started_the_session(acme, admin_acme, is_resume):
    session, start_node = _started_session(acme, admin_acme)
    reloaded = Session.objects.get(pk=session.pk)

    session_data = SessionManagerService().create_session_data(
        session=reloaded, start_node=start_node, is_resume=is_resume
    )

    assert session_data.initiator.kind == SessionPrincipal.ActionKind.USER
    assert session_data.initiator.trigger_type == "manual"
    assert session_data.initiator.user_email == admin_acme.email
    assert session_data.initiator.trigger_flow_name is None


@pytest.mark.django_db
def test_session_data_names_the_flow_that_dispatched_the_session(acme, admin_acme):
    parent, _ = _started_session(acme, admin_acme, graph_name="parent-flow")
    child, start_node = _started_session(
        acme,
        admin_acme,
        trigger=TriggerSpec.dispatched_by_flow(parent.pk, parent.pk),
        graph_name="child-flow",
    )

    session_data = SessionManagerService().create_session_data(
        session=Session.objects.get(pk=child.pk), start_node=start_node
    )

    assert session_data.initiator.trigger_type == "dispatched_by_flow"
    assert session_data.initiator.trigger_flow_name == "parent-flow"
    assert session_data.initiator.user_email == admin_acme.email


@pytest.mark.django_db
def test_session_without_a_principal_has_no_initiator(acme, admin_acme):
    session, start_node = _started_session(acme, admin_acme)
    SessionPrincipal.objects.filter(session=session).delete()
    reloaded = Session.objects.get(pk=session.pk)

    session_data = SessionManagerService().create_session_data(
        session=reloaded, start_node=start_node, is_resume=True
    )

    assert session_data.initiator is None
