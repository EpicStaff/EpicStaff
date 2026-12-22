"""Which sessions a filtered session export carries, and the cap on how many."""

from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from rest_framework.exceptions import NotFound

from tables.exceptions import TooManySessionsToExportError
from tables.filters import SessionFilter
from tables.models import Graph, Session
from tables.models.session_models import SessionTrigger
from tables.services.session_export_selection import select_sessions_to_export
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db


@pytest.fixture
def flow(acme):
    return Graph.objects.create(name="Selected flow", org=acme)


@pytest.fixture
def other_flow(acme):
    return Graph.objects.create(name="Other flow", org=acme)


def _session(
    flow,
    parent=None,
    *,
    status=Session.SessionStatus.END,
    created_at=None,
    finished_at=None,
) -> Session:
    session = Session.objects.create(
        graph=flow, status=status, variables={}, parent_session=parent
    )
    update = {}
    if created_at is not None:
        update["created_at"] = created_at
    if finished_at is not None:
        update["finished_at"] = finished_at
    if update:
        Session.objects.filter(pk=session.pk).update(**update)
        session.refresh_from_db()
    return session


def _trigger(session, trigger_type, *, is_test_run=False) -> SessionTrigger:
    extra = {SessionTrigger.TEST_RUN_EXTRA_KEY: True} if is_test_run else {}
    return SessionTrigger.objects.create(
        session=session, trigger_type=trigger_type, extra=extra
    )


def _list_ids(filters: dict, base_qs) -> set[int]:
    return set(SessionFilter(data=filters, queryset=base_qs).qs.values_list("id", flat=True))


def _base_qs(org_id: int):
    return Session.objects.visible_in_org(org_id).filter(parent_session_id=None)


@pytest.mark.parametrize(("sessions", "allowed"), [(2, True), (3, False)])
def test_a_filter_may_select_up_to_the_limit(acme, flow, sessions, allowed):
    created = [_session(flow).id for _ in range(sessions)]

    if allowed:
        assert select_sessions_to_export(acme.id, {}, limit=2) == created
    else:
        with pytest.raises(TooManySessionsToExportError):
            select_sessions_to_export(acme.id, {}, limit=2)


def test_only_top_level_sessions_of_the_org_are_selected(acme, beta, flow):
    parent = _session(flow)
    _session(flow, parent=parent)
    _session(Graph.objects.create(name="Theirs", org=beta))

    assert select_sessions_to_export(acme.id, {}, limit=10) == [parent.id]


def test_no_match_is_not_found(acme, flow):
    _session(flow)

    with pytest.raises(NotFound):
        select_sessions_to_export(acme.id, {"status": ["error"]}, limit=10)


def test_another_orgs_flow_is_not_found(acme, beta):
    foreign = Graph.objects.create(name="Theirs", org=beta)
    _session(foreign)

    with pytest.raises(NotFound):
        select_sessions_to_export(acme.id, {"graph_id": foreign.id}, limit=10)


def test_export_matches_list_for_single_trigger_type(acme, flow):
    scheduled = _session(flow)
    _trigger(scheduled, SessionTrigger.TriggerType.SCHEDULE)
    manual = _session(flow)
    _trigger(manual, SessionTrigger.TriggerType.MANUAL)

    expected = _list_ids({"trigger_type": "schedule"}, _base_qs(acme.id))
    exported = set(select_sessions_to_export(acme.id, {"trigger_type": ["schedule"]}, limit=10))

    assert exported == expected == {scheduled.id}


def test_export_matches_list_for_multi_trigger_type(acme, flow):
    scheduled = _session(flow)
    _trigger(scheduled, SessionTrigger.TriggerType.SCHEDULE)
    webhook = _session(flow)
    _trigger(webhook, SessionTrigger.TriggerType.WEBHOOK)
    manual = _session(flow)
    _trigger(manual, SessionTrigger.TriggerType.MANUAL)

    expected = _list_ids({"trigger_type": "schedule,webhook"}, _base_qs(acme.id))
    exported = set(
        select_sessions_to_export(
            acme.id, {"trigger_type": ["schedule", "webhook"]}, limit=10
        )
    )

    assert exported == expected == {scheduled.id, webhook.id}


def test_export_matches_list_for_is_test_run_true(acme, flow):
    test_run = _session(flow)
    _trigger(test_run, SessionTrigger.TriggerType.MANUAL, is_test_run=True)
    live = _session(flow)
    _trigger(live, SessionTrigger.TriggerType.MANUAL, is_test_run=False)

    expected = _list_ids({"is_test_run": "true"}, _base_qs(acme.id))
    exported = set(select_sessions_to_export(acme.id, {"is_test_run": True}, limit=10))

    assert exported == expected == {test_run.id}


def test_export_matches_list_for_is_test_run_false_is_the_complement(acme, flow):
    test_run = _session(flow)
    _trigger(test_run, SessionTrigger.TriggerType.MANUAL, is_test_run=True)
    live = _session(flow)
    _trigger(live, SessionTrigger.TriggerType.MANUAL, is_test_run=False)
    no_trigger = _session(flow)

    expected = _list_ids({"is_test_run": "false"}, _base_qs(acme.id))
    exported = set(select_sessions_to_export(acme.id, {"is_test_run": False}, limit=10))

    assert exported == expected == {live.id, no_trigger.id}


def test_export_matches_list_for_duration_lt_excludes_unfinished(acme, flow):
    start = datetime(2026, 1, 1, 12, 0, tzinfo=dt_timezone.utc)
    short = _session(flow, created_at=start, finished_at=start + timedelta(seconds=10))
    long = _session(flow, created_at=start, finished_at=start + timedelta(seconds=100))
    unfinished = _session(flow, created_at=start, finished_at=None)

    expected = _list_ids({"duration_lt": "50"}, _base_qs(acme.id))
    exported = set(select_sessions_to_export(acme.id, {"duration_lt": 50}, limit=10))

    assert exported == expected == {short.id}
    assert unfinished.id not in exported


def test_export_matches_list_for_duration_gt_excludes_unfinished(acme, flow):
    start = datetime(2026, 1, 1, 12, 0, tzinfo=dt_timezone.utc)
    short = _session(flow, created_at=start, finished_at=start + timedelta(seconds=10))
    long = _session(flow, created_at=start, finished_at=start + timedelta(seconds=100))
    _session(flow, created_at=start, finished_at=None)

    expected = _list_ids({"duration_gt": "50"}, _base_qs(acme.id))
    exported = set(select_sessions_to_export(acme.id, {"duration_gt": 50}, limit=10))

    assert exported == expected == {long.id}


def test_export_matches_list_for_duration_lte_and_gte_boundaries(acme, flow):
    start = datetime(2026, 1, 1, 12, 0, tzinfo=dt_timezone.utc)
    boundary = _session(flow, created_at=start, finished_at=start + timedelta(seconds=50))
    above = _session(flow, created_at=start, finished_at=start + timedelta(seconds=60))
    below = _session(flow, created_at=start, finished_at=start + timedelta(seconds=40))

    expected_lte = _list_ids({"duration_lte": "50"}, _base_qs(acme.id))
    exported_lte = set(
        select_sessions_to_export(acme.id, {"duration_lte": 50}, limit=10)
    )
    assert exported_lte == expected_lte == {boundary.id, below.id}

    expected_gte = _list_ids({"duration_gte": "50"}, _base_qs(acme.id))
    exported_gte = set(
        select_sessions_to_export(acme.id, {"duration_gte": 50}, limit=10)
    )
    assert exported_gte == expected_gte == {boundary.id, above.id}


def test_export_matches_list_for_created_at_range(acme, flow):
    before = datetime(2026, 1, 1, tzinfo=dt_timezone.utc)
    inside = datetime(2026, 6, 1, tzinfo=dt_timezone.utc)
    after = datetime(2026, 12, 1, tzinfo=dt_timezone.utc)
    _session(flow, created_at=before)
    middle = _session(flow, created_at=inside)
    _session(flow, created_at=after)

    filters = {
        "created_at_after": datetime(2026, 3, 1, tzinfo=dt_timezone.utc),
        "created_at_before": datetime(2026, 9, 1, tzinfo=dt_timezone.utc),
    }
    list_filters = {
        "created_at_after": "2026-03-01T00:00:00+00:00",
        "created_at_before": "2026-09-01T00:00:00+00:00",
    }

    expected = _list_ids(list_filters, _base_qs(acme.id))
    exported = set(select_sessions_to_export(acme.id, filters, limit=10))

    assert exported == expected == {middle.id}


def test_export_matches_list_for_multi_graph_name(acme, flow, other_flow):
    picked_a = _session(flow)
    picked_b = _session(other_flow)
    skipped = _session(Graph.objects.create(name="Not picked", org=acme))

    expected = _list_ids(
        {"graph_name": f"{flow.name},{other_flow.name}"}, _base_qs(acme.id)
    )
    exported = set(
        select_sessions_to_export(
            acme.id, {"graph_name": [flow.name, other_flow.name]}, limit=10
        )
    )

    assert exported == expected == {picked_a.id, picked_b.id}


def test_export_matches_list_for_combined_filters(acme, flow, other_flow):
    start = datetime(2026, 1, 1, 12, 0, tzinfo=dt_timezone.utc)
    kept = _session(
        flow,
        status=Session.SessionStatus.END,
        created_at=start,
        finished_at=start + timedelta(seconds=20),
    )
    _trigger(kept, SessionTrigger.TriggerType.SCHEDULE, is_test_run=False)

    wrong_status = _session(
        flow,
        status=Session.SessionStatus.ERROR,
        created_at=start,
        finished_at=start + timedelta(seconds=20),
    )
    _trigger(wrong_status, SessionTrigger.TriggerType.SCHEDULE)

    wrong_trigger = _session(
        flow,
        status=Session.SessionStatus.END,
        created_at=start,
        finished_at=start + timedelta(seconds=20),
    )
    _trigger(wrong_trigger, SessionTrigger.TriggerType.MANUAL)

    wrong_duration = _session(
        flow,
        status=Session.SessionStatus.END,
        created_at=start,
        finished_at=start + timedelta(seconds=500),
    )
    _trigger(wrong_duration, SessionTrigger.TriggerType.SCHEDULE)

    wrong_flow = _session(
        other_flow,
        status=Session.SessionStatus.END,
        created_at=start,
        finished_at=start + timedelta(seconds=20),
    )
    _trigger(wrong_flow, SessionTrigger.TriggerType.SCHEDULE)

    filters = {
        "graph_name": [flow.name],
        "status": ["end"],
        "trigger_type": ["schedule"],
        "is_test_run": False,
        "duration_lt": 60,
    }
    list_filters = {
        "graph_name": flow.name,
        "status": "end",
        "trigger_type": "schedule",
        "is_test_run": "false",
        "duration_lt": "60",
    }

    expected = _list_ids(list_filters, _base_qs(acme.id))
    exported = set(select_sessions_to_export(acme.id, filters, limit=10))

    assert exported == expected == {kept.id}
