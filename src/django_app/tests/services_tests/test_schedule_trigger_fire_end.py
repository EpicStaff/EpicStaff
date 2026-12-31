"""A fired schedule runs its flow until its end, then switches itself off and tells the Manager.

The run and the switch-off are separate transactions: the switch-off locks the flow row
before the node row, like every write through the API, so the two cannot deadlock, and it
decides on what the node says by then, so a schedule the user extended meanwhile keeps
running. The tests of that run the switch-off in a second connection while a PATCH of the
same node is in progress.
"""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from django.db.models.signals import pre_save
from django.urls import reverse
from django.utils import timezone

from tables.models import Session
from tables.models.graph_models import ScheduleTriggerNode
from tables.services.schedule_trigger_service import ScheduleTriggerService
from tests.helpers import ConcurrentCall, start_to_end_graph
from tests.schedule_channel_fixtures import *  # noqa: F401,F403
from tests.schedule_channel_fixtures import published_messages

START = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)

RUNS_USED_UP = {
    "end_type": ScheduleTriggerNode.EndType.AFTER_N_RUNS,
    "max_runs": 3,
    "current_runs": 3,
}
ONE_RUN_LEFT = {**RUNS_USED_UP, "current_runs": 2}
END_DATE_PASSED = {
    "end_type": ScheduleTriggerNode.EndType.ON_DATE,
    "end_date_time": START + timedelta(days=1),
}
RUN_ONCE = {
    "run_mode": ScheduleTriggerNode.RunMode.ONCE,
    "every": None,
    "unit": None,
    "end_type": ScheduleTriggerNode.EndType.NEVER,
}


@pytest.fixture
def scheduled_flow(default_org, redis_client_mock):
    """A flow a session can be started for; what it sends to crew goes to a mock."""
    return start_to_end_graph("scheduled-flow", default_org)


def _active_node(graph, **overrides) -> ScheduleTriggerNode:
    fields = {
        "graph": graph,
        "node_name": "hourly",
        "is_active": True,
        "run_mode": ScheduleTriggerNode.RunMode.REPEAT,
        "start_date_time": START,
        "every": 1,
        "unit": ScheduleTriggerNode.TimeUnit.HOURS,
        "next_run_date_time": timezone.now(),
        **overrides,
    }
    return ScheduleTriggerNode.objects.create(**fields)


def _published_updates(manager_channel) -> list[tuple[str, int, bool]]:
    """(action, node id, is_active) of every node event sent to the Manager."""
    return [
        (data["action"], data["node"]["id"], data["node"]["is_active"])
        for data in (message["data"] for message in published_messages(manager_channel))
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("end", "sessions_started", "runs_counted"),
    [
        pytest.param(ONE_RUN_LEFT, 1, 3, id="last-run"),
        pytest.param(RUNS_USED_UP, 0, 3, id="runs-used-up"),
        pytest.param(END_DATE_PASSED, 0, 0, id="end-date-passed"),
    ],
)
def test_a_fire_at_the_end_of_the_schedule_switches_the_node_off(
    scheduled_flow,
    manager_channel,
    django_capture_on_commit_callbacks,
    end,
    sessions_started,
    runs_counted,
):
    node = _active_node(scheduled_flow, **end)

    with django_capture_on_commit_callbacks(execute=True):
        ScheduleTriggerService().handle_schedule_trigger(node.pk)

    assert Session.objects.filter(graph=scheduled_flow).count() == sessions_started
    node.refresh_from_db()
    assert node.current_runs == runs_counted
    assert (node.is_active, node.next_run_date_time) == (False, None)
    assert _published_updates(manager_channel) == [("update", node.pk, False)]


@contextmanager
def _while_the_next_save_is_in_progress(action):
    """Run `action` inside the next save of a schedule node, just before its row is written.

    In a PATCH that is after it locked the flow and read the node."""

    def run_once(**_kwargs):
        pre_save.disconnect(run_once, sender=ScheduleTriggerNode)
        action()

    pre_save.connect(run_once, sender=ScheduleTriggerNode, weak=False)
    try:
        yield
    finally:
        pre_save.disconnect(run_once, sender=ScheduleTriggerNode)


def _patch_during(call: ConcurrentCall, client, node, body: dict):
    """PATCH the node, with `call` started, and waiting for the PATCH, halfway through it."""
    with _while_the_next_save_is_in_progress(call.start_and_wait_until_blocked):
        response = client.patch(
            reverse("scheduletriggernode-detail", args=[node.pk]), body, format="json"
        )
    call.result()
    return response


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("schedule", "switch_off"),
    [
        pytest.param(
            RUNS_USED_UP, ScheduleTriggerService.handle_schedule_trigger, id="fire-at-the-end"
        ),
        pytest.param(RUNS_USED_UP, ScheduleTriggerService.deactivate_node, id="deactivate"),
        pytest.param(
            RUN_ONCE,
            lambda service, node_id: service.mark_missed(node_id, START),
            id="missed-run",
        ),
    ],
)
def test_a_node_patched_while_it_is_switched_off_gets_both_changes(
    scheduled_flow, auth_client, manager_channel, schedule, switch_off
):
    node = _active_node(scheduled_flow, **schedule)
    switching_off = ConcurrentCall(lambda: switch_off(ScheduleTriggerService(), node.pk))

    response = _patch_during(switching_off, auth_client, node, {"node_name": "renamed"})

    assert response.status_code == 200, response.content
    node.refresh_from_db()
    assert (node.node_name, node.is_active) == ("renamed", False)


@pytest.mark.django_db(transaction=True)
def test_a_schedule_extended_between_its_last_run_and_the_switch_off_stays_active(
    scheduled_flow, auth_client, manager_channel
):
    node = _active_node(scheduled_flow, **ONE_RUN_LEFT)
    fire = ConcurrentCall(lambda: ScheduleTriggerService().handle_schedule_trigger(node.pk))
    extended = {"schedule": {"end": {"type": "after_n_runs", "max_runs": 10}}}

    response = _patch_during(fire, auth_client, node, extended)

    assert response.status_code == 200, response.content
    assert Session.objects.filter(graph=scheduled_flow).count() == 1
    node.refresh_from_db()
    assert (node.is_active, node.max_runs) == (True, 10)
    assert node.next_run_date_time is not None
