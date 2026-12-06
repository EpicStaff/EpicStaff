"""A session started by another session's flow names that flow, for "Started by flow X (session #N)"."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph
from tables.models.session_models import Session, SessionTrigger
from tables.services.trigger_spec import TriggerSpec
from tests.entity_permission_fixtures import client_of, give_rule, make_role
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def acme_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


def _session(graph: Graph, trigger: TriggerSpec) -> Session:
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.END)
    SessionTrigger.objects.create(session=session, **trigger.to_fields())
    return session


def _started_by(parent: Session, trigger_type: str) -> TriggerSpec:
    if trigger_type == SessionTrigger.TriggerType.PARENT_FLOW:
        return TriggerSpec.parent_flow(parent.pk)
    return TriggerSpec.dispatched_by_flow(parent.pk, parent.pk)


def _trigger_of(client, session: Session, *, detailed: bool) -> dict:
    if detailed:
        response = client.get(reverse("session-detail", args=[session.pk]))
        assert response.status_code == 200, response.content
        return response.json()["trigger"]
    response = client.get(reverse("session-list"), {"detailed": "false", "page_size": 100})
    assert response.status_code == 200, response.content
    [row] = [row for row in response.json()["results"] if row["id"] == session.pk]
    return row["trigger"]


@pytest.fixture
def parent_flow(acme):
    return Graph.objects.create(name="Lead intake", org=acme)


@pytest.fixture
def child_flow(acme):
    return Graph.objects.create(name="Send follow-up", org=acme)


@pytest.mark.django_db
@pytest.mark.parametrize("detailed", [True, False], ids=["detail", "light_list"])
@pytest.mark.parametrize("trigger_type", ["dispatched_by_flow", "parent_flow"])
def test_session_started_by_a_flow_names_that_flow(
    acme_client, parent_flow, child_flow, detailed, trigger_type
):
    parent = _session(parent_flow, TriggerSpec.manual())
    child = _session(child_flow, _started_by(parent, trigger_type))

    trigger = _trigger_of(acme_client, child, detailed=detailed)

    assert trigger["trigger_type"] == trigger_type
    assert trigger["trigger_id"] == parent.pk
    assert trigger["triggered_by_session_graph_id"] == parent_flow.pk
    assert trigger["triggered_by_session_graph_name"] == "Lead intake"


def _delete_parent_session(parent: Session) -> None:
    parent.delete()


def _bin_parent_flow(parent: Session) -> None:
    Graph.all_objects.filter(pk=parent.graph_id).update(
        active=False, soft_deleted_at=timezone.now()
    )


def _delete_parent_flow_link(parent: Session) -> None:
    Session.objects.filter(pk=parent.pk).update(graph=None)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "lose_parent", [_delete_parent_session, _bin_parent_flow, _delete_parent_flow_link]
)
def test_starting_flow_is_null_once_it_is_gone(acme_client, parent_flow, child_flow, lose_parent):
    parent = _session(parent_flow, TriggerSpec.manual())
    child = _session(child_flow, TriggerSpec.dispatched_by_flow(parent.pk, parent.pk))
    lose_parent(parent)

    trigger = _trigger_of(acme_client, child, detailed=True)

    assert trigger["triggered_by_session_graph_id"] is None
    assert trigger["triggered_by_session_graph_name"] is None


@pytest.mark.django_db
@pytest.mark.parametrize("detailed", [True, False], ids=["detail", "light_list"])
def test_starting_flow_of_another_organization_is_never_shown(
    acme_client, beta, child_flow, detailed
):
    foreign_flow = Graph.objects.create(name="Beta secret pipeline", org=beta)
    foreign_parent = _session(foreign_flow, TriggerSpec.manual())
    child = _session(child_flow, TriggerSpec.dispatched_by_flow(foreign_parent.pk, foreign_parent.pk))

    trigger = _trigger_of(acme_client, child, detailed=detailed)

    assert trigger["triggered_by_session_graph_id"] is None
    assert trigger["triggered_by_session_graph_name"] is None



@pytest.mark.django_db
@pytest.mark.parametrize("detailed", [True, False], ids=["detail", "light_list"])
def test_starting_flow_the_reader_cannot_view_is_named_without_its_id(
    django_user_model, acme, parent_flow, child_flow, detailed
):
    support = make_role(acme, "Support", **{ResourceType.FLOWS.value: int(Permission.READ)})
    give_rule(support, parent_flow, 0)
    user = django_user_model.objects.create_user(
        email="support@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=support)
    parent = _session(parent_flow, TriggerSpec.manual())
    child = _session(child_flow, TriggerSpec.dispatched_by_flow(parent.pk, parent.pk))

    trigger = _trigger_of(client_of(user, acme), child, detailed=detailed)

    assert trigger["triggered_by_session_graph_id"] is None
    assert trigger["triggered_by_session_graph_name"] == "Lead intake"

def _list_queries(client, *, detailed: bool) -> int:
    with CaptureQueriesContext(connection) as queries:
        response = client.get(
            reverse("session-list"), {"detailed": str(detailed).lower(), "page_size": 100}
        )
    assert response.status_code == 200, response.content
    return len(queries.captured_queries)


@pytest.mark.django_db
@pytest.mark.parametrize("detailed", [True, False], ids=["detailed", "light"])
def test_list_queries_do_not_grow_per_row(acme_client, parent_flow, child_flow, detailed):
    def add_started_sessions(count: int) -> None:
        for _ in range(count):
            parent = _session(parent_flow, TriggerSpec.manual())
            _session(child_flow, TriggerSpec.dispatched_by_flow(parent.pk, parent.pk))

    add_started_sessions(2)
    queries_for_four_rows = _list_queries(acme_client, detailed=detailed)
    add_started_sessions(4)
    queries_for_twelve_rows = _list_queries(acme_client, detailed=detailed)

    assert queries_for_twelve_rows == queries_for_four_rows
