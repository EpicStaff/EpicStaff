from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from tables.models import Graph, Session
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

URL = reverse("dashboard-live")


def _get(client, org):
    return client.get(URL, HTTP_X_ORGANIZATION_ID=str(org.id))


def _session(flow, status, parent=None, minutes_ago=0):
    session = Session.objects.create(
        graph=flow, status=status, status_updated_at=timezone.now(), parent_session=parent
    )
    Session.objects.filter(pk=session.pk).update(
        created_at=timezone.now() - timedelta(minutes=minutes_ago)
    )
    return session


def test_member_without_dashboard_read_is_refused(client_as, member_only, acme):
    response = _get(client_as(member_only), acme)

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_counts_live_root_sessions_of_own_org(client_as, admin_acme, acme, beta):
    flow = Graph.objects.create(name="Orders", org=acme)
    root = _session(flow, Session.SessionStatus.RUN)
    _session(flow, Session.SessionStatus.RUN, parent=root)
    _session(flow, Session.SessionStatus.PENDING)
    _session(flow, Session.SessionStatus.END)
    _session(Graph.objects.create(name="Foreign", org=beta), Session.SessionStatus.RUN)

    data = _get(client_as(admin_acme), acme).data

    assert data["pending"] == 1
    assert data["running"] == 1
    assert data["waiting_for_user"] == 0
    assert data["waiting"] == []


def test_lists_oldest_waiting_sessions_first_and_keeps_seven(client_as, admin_acme, acme):
    flow = Graph.objects.create(name="Orders", org=acme)
    waiting = [
        _session(flow, Session.SessionStatus.WAIT_FOR_USER, minutes_ago=minutes)
        for minutes in range(9)
    ]

    data = _get(client_as(admin_acme), acme).data

    assert data["waiting_for_user"] == 9
    oldest_first = [session.id for session in reversed(waiting)]
    assert [row["session_id"] for row in data["waiting"]] == oldest_first[:7]
    assert data["waiting"][0]["graph_name"] == "Orders"
