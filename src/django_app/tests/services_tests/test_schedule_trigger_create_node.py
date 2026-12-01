"""Creating a schedule node is all-or-nothing.

If the first next run cannot be computed, no row is left behind and the Manager is not
told about a node: a half-created active row would otherwise reach the Manager and be
retried on every start-up.
"""

from datetime import UTC, datetime

import pytest

from tables.models import Graph
from tables.models.graph_models import ScheduleTriggerNode
from tables.services.schedule_trigger_service import ScheduleTriggerService
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def acme_graph(acme):
    return Graph.objects.create(name="schedule-create-node-flow", org=acme)


def _repeat_node_data(graph: Graph, **overrides) -> dict:
    return {
        "graph": graph,
        "node_name": "Daily",
        "is_active": True,
        "run_mode": "repeat",
        "timezone": "UTC",
        "start_date_time": datetime(2030, 1, 1, 9, 0, tzinfo=UTC),
        "every": 1,
        "unit": "days",
        "end_type": "never",
    } | overrides


@pytest.mark.django_db
def test_create_node_stores_the_first_next_run(acme_graph):
    node = ScheduleTriggerService().create_node(_repeat_node_data(acme_graph))

    stored = ScheduleTriggerNode.objects.get(pk=node.pk)
    assert stored.next_run_date_time == datetime(2030, 1, 1, 9, 0, tzinfo=UTC)


@pytest.mark.django_db
def test_create_node_stores_the_first_run_counted_from_the_start_week(acme_graph):
    # Wednesday 2030-11-27 09:00 Kyiv: the Monday of that week has passed, so the next one
    # on the two-week grid is 2030-12-09, not 2030-12-02 (an odd ISO week number).
    data = _repeat_node_data(
        acme_graph,
        timezone="Europe/Kyiv",
        start_date_time=datetime(2030, 11, 27, 7, 0, tzinfo=UTC),
        every=2,
        unit="weeks",
        weekdays=["mon"],
    )

    node = ScheduleTriggerService().create_node(data)

    stored = ScheduleTriggerNode.objects.get(pk=node.pk)
    assert stored.next_run_date_time == datetime(2030, 12, 9, 7, 0, tzinfo=UTC)


@pytest.mark.django_db
def test_create_node_leaves_no_row_when_the_next_run_cannot_be_computed(
    acme_graph, django_capture_on_commit_callbacks
):
    # A weekday APScheduler refuses: the validator rejects it at the API, so only a
    # caller bypassing it reaches the trigger builder with it.
    data = _repeat_node_data(acme_graph, weekdays=["someday"])

    with django_capture_on_commit_callbacks() as callbacks, pytest.raises(ValueError):
        ScheduleTriggerService().create_node(data)

    assert not ScheduleTriggerNode.objects.filter(graph=acme_graph).exists()
    assert callbacks == []
