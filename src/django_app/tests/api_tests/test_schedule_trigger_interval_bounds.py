"""A repeat schedule's `every` must be at most one year in its unit.

The manager skips a schedule over that bound, so it must be rejected when the node is
saved, not stored.
"""

from datetime import UTC, datetime

import pytest
from django.urls import reverse
from rest_framework import status

from tables.models import Graph
from tables.models.graph_models import ScheduleTriggerNode
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def admin_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.fixture
def acme_graph(acme):
    return Graph.objects.create(name="schedule-interval-bounds-flow", org=acme)


def _repeat_schedule(every: int, unit: str) -> dict:
    return {
        "run_mode": "repeat",
        "timezone": "UTC",
        "start_date_time": "2030-01-01T09:00:00",
        "interval": {"every": every, "unit": unit},
        "end": {"type": "never"},
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("every", "unit"),
    [
        pytest.param(1_000_000_000, "days", id="days-beyond-timedelta-range"),
        pytest.param(53, "weeks", id="weeks-beyond-one-year"),
        pytest.param(13, "months", id="months-beyond-one-year"),
    ],
)
def test_create_rejects_every_longer_than_one_year(admin_client, acme_graph, every, unit):
    response = admin_client.post(
        reverse("scheduletriggernode-list"),
        {
            "graph": acme_graph.id,
            "node_name": "Too far apart",
            "is_active": True,
            "schedule": _repeat_schedule(every, unit),
        },
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert "every" in str(response.data)
    assert not ScheduleTriggerNode.objects.filter(graph=acme_graph).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("every", "unit"),
    [
        pytest.param(365, "days", id="days"),
        pytest.param(52, "weeks", id="weeks"),
        pytest.param(12, "months", id="months"),
    ],
)
def test_create_accepts_every_at_the_unit_maximum(admin_client, acme_graph, every, unit):
    response = admin_client.post(
        reverse("scheduletriggernode-list"),
        {
            "graph": acme_graph.id,
            "node_name": "Far apart",
            "is_active": True,
            "schedule": _repeat_schedule(every, unit),
        },
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    node = ScheduleTriggerNode.objects.get(graph=acme_graph)
    assert (node.every, node.unit, node.is_active) == (every, unit, True)
    assert node.next_run_date_time is not None


@pytest.mark.django_db
def test_activating_a_stored_node_with_out_of_range_every_is_rejected(admin_client, acme_graph):
    # Saved before the API bounded `every`, or imported (imports arrive inactive).
    node = ScheduleTriggerNode.objects.create(
        graph=acme_graph,
        node_name="Legacy",
        is_active=False,
        run_mode="repeat",
        timezone="UTC",
        start_date_time=datetime(2030, 1, 1, 9, 0, tzinfo=UTC),
        every=13,
        unit="months",
        end_type="never",
    )

    response = admin_client.patch(
        reverse("scheduletriggernode-detail", args=[node.id]),
        {"is_active": True},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert "every" in str(response.data)
    node.refresh_from_db()
    assert node.is_active is False


def _legacy_node(graph, *, is_active: bool) -> ScheduleTriggerNode:
    # `every` longer than a year, saved before the API bounded it.
    return ScheduleTriggerNode.objects.create(
        graph=graph,
        node_name="Legacy",
        is_active=is_active,
        run_mode="repeat",
        timezone="UTC",
        start_date_time=datetime(2030, 1, 1, 9, 0, tzinfo=UTC),
        next_run_date_time=datetime(2030, 1, 1, 9, 0, tzinfo=UTC) if is_active else None,
        every=13,
        unit="months",
        end_type="never",
    )


@pytest.mark.django_db
def test_an_active_stored_node_with_out_of_range_every_can_be_deactivated(admin_client, acme_graph):
    node = _legacy_node(acme_graph, is_active=True)

    response = admin_client.patch(
        reverse("scheduletriggernode-detail", args=[node.id]),
        {"is_active": False},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    node.refresh_from_db()
    assert (node.is_active, node.every, node.unit) == (False, 13, "months")


@pytest.mark.django_db
def test_an_inactive_stored_node_with_out_of_range_every_can_be_renamed(admin_client, acme_graph):
    node = _legacy_node(acme_graph, is_active=False)

    response = admin_client.patch(
        reverse("scheduletriggernode-detail", args=[node.id]),
        {"node_name": "Renamed"},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    node.refresh_from_db()
    assert node.node_name == "Renamed"


@pytest.mark.django_db
def test_a_flow_save_resending_an_inactive_stored_out_of_range_every_succeeds(
    admin_client, acme_graph
):
    node = _legacy_node(acme_graph, is_active=False)
    acme_graph.refresh_from_db()

    response = admin_client.post(
        reverse("graphs-save-flow", args=[acme_graph.id]),
        {
            "save_version": acme_graph.save_version,
            "schedule_trigger_node_list": [
                {
                    "id": node.id,
                    "graph": acme_graph.id,
                    "node_name": "Moved",
                    "is_active": False,
                    "metadata": {"position": {"x": 10, "y": 20}},
                    "schedule": _repeat_schedule(13, "months"),
                }
            ],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    node.refresh_from_db()
    assert (node.node_name, node.every, node.unit) == ("Moved", 13, "months")


@pytest.mark.django_db
def test_changing_every_on_a_stored_node_to_another_out_of_range_value_is_rejected(
    admin_client, acme_graph
):
    node = _legacy_node(acme_graph, is_active=False)

    response = admin_client.patch(
        reverse("scheduletriggernode-detail", args=[node.id]),
        {"schedule": {"interval": {"every": 24, "unit": "months"}}},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert "every" in str(response.data)
    node.refresh_from_db()
    assert node.every == 13
