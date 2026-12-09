import pytest
from django.urls import reverse
from rest_framework import status
from dashboard.models import DashboardActiveTrigger
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

URL = reverse("dashboard-active-triggers")


def _get(client, org, **params):
    return client.get(URL, params, HTTP_X_ORGANIZATION_ID=str(org.id))


def _trigger(org, node_id, trigger_type="webhook", graph_id=1, graph_name="Flow"):
    return DashboardActiveTrigger.objects.create(
        org=org,
        trigger_type=trigger_type,
        node_id=node_id,
        node_name=f"Node {node_id}",
        graph_id=graph_id,
        graph_name=graph_name,
    )


def test_member_without_dashboard_read_is_refused(client_as, member_only, acme):
    response = _get(client_as(member_only), acme)

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_pages_are_sorted_and_limited(client_as, admin_acme, acme):
    for node_id in range(3):
        _trigger(acme, node_id, "webhook")
    _trigger(acme, 10, "schedule")

    response = _get(client_as(admin_acme), acme, limit=2, offset=0)

    assert response.status_code == status.HTTP_200_OK
    assert response.data["count"] == 4
    assert [row["node_id"] for row in response.data["results"]] == [10, 0]
    assert response.data["next"]


def test_filters_by_type_and_flow_but_flows_list_stays_full(client_as, admin_acme, acme):
    _trigger(acme, 1, "webhook", graph_id=1, graph_name="Alpha")
    _trigger(acme, 2, "schedule", graph_id=1, graph_name="Alpha")
    _trigger(acme, 3, "webhook", graph_id=2, graph_name="Beta")
    _trigger(acme, 4, "telegram", graph_id=3, graph_name="Gamma")
    client = client_as(admin_acme)

    by_type = _get(client, acme, trigger_type=["webhook", "telegram"])
    by_flow = _get(client, acme, graph_id=[1])

    assert {row["node_id"] for row in by_type.data["results"]} == {1, 3, 4}
    assert {row["node_id"] for row in by_flow.data["results"]} == {1, 2}
    assert by_flow.data["flows"] == [
        {"graph_id": 1, "graph_name": "Alpha"},
        {"graph_id": 2, "graph_name": "Beta"},
        {"graph_id": 3, "graph_name": "Gamma"},
    ]


def test_unknown_trigger_type_is_rejected(client_as, admin_acme, acme):
    response = _get(client_as(admin_acme), acme, trigger_type="email")

    assert response.status_code == status.HTTP_400_BAD_REQUEST


def test_only_active_org_triggers_are_listed(client_as, admin_acme, acme, beta):
    _trigger(acme, 1)
    _trigger(beta, 2)

    response = _get(client_as(admin_acme), acme)

    assert [row["node_id"] for row in response.data["results"]] == [1]
