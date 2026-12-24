"""The manager's sweep queries, run against the real schema.

Manager has no ORM; it runs these SQL constants through SQLAlchemy `text()`, so they bind
`:name` parameters. Django's cursor binds `%(name)s`, so `_select_ids` rewrites the binds it
is given and nothing else.
"""

from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone

from tables.models import Graph, Session
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

RETRY_AFTER_SECONDS = 60

pytestmark = pytest.mark.django_db


def _select_ids(sql: str, **params) -> set[int]:
    for name in params:
        sql = sql.replace(f":{name}", f"%({name})s")
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return {row[0] for row in cursor.fetchall()}


@pytest.fixture
def graph(acme):
    return Graph.objects.create(name="Refunds", org=acme)


def _session(
    graph, status: str, idle_seconds: int, time_to_live: int = 60, time_to_live_used: int = 0
) -> Session:
    session = Session.objects.create(graph=graph, status=status, time_to_live=time_to_live)
    # Crew's status updates use .update(), so status_updated_at is set the same way here.
    Session.objects.filter(pk=session.pk).update(
        status_updated_at=timezone.now() - timedelta(seconds=idle_seconds)
    )
    if time_to_live_used:
        Session.objects.filter(pk=session.pk).update(time_to_live_used=time_to_live_used)
    return session


MINUTE = 60
HOUR = 3600


@pytest.mark.parametrize(
    ("status", "time_to_live", "time_to_live_used", "idle_seconds", "picked"),
    [
        pytest.param("run", 60, 0, 120, True, id="running-past-its-ttl"),
        pytest.param("pending", 60, 0, 120, True, id="pending-past-its-ttl"),
        pytest.param("wait_for_user", 60, 0, 120, False, id="waiting-for-approval"),
        pytest.param("run", 60, 0, 10, False, id="running-within-its-ttl"),
        pytest.param("run", 0, 0, 120, False, id="ttl-0-never-expires"),
        # 40 of 60 minutes ran before the pause; the resumed session has 20 minutes left.
        pytest.param("run", HOUR, 40 * MINUTE, 21 * MINUTE, True, id="resumed-past-the-rest"),
        pytest.param("run", HOUR, 40 * MINUTE, 19 * MINUTE, False, id="resumed-within-the-rest"),
        pytest.param("pending", HOUR, 40 * MINUTE, 21 * MINUTE, True, id="pending-resume-past"),
        pytest.param("run", HOUR, 0, 59 * MINUTE, False, id="no-pause-keeps-the-full-ttl"),
        pytest.param("run", HOUR, HOUR, 1, True, id="resumed-with-nothing-left"),
        pytest.param("run", 0, 40 * MINUTE, 21 * MINUTE, False, id="ttl-0-resumed-never"),
        pytest.param(
            "wait_for_user", HOUR, 40 * MINUTE, 21 * MINUTE, False, id="waiting-after-a-pause"
        ),
    ],
)
def test_the_ttl_query_counts_running_time_from_earlier_stretches(
    graph, status, time_to_live, time_to_live_used, idle_seconds, picked
):
    from src.shared.session_sweep_queries import OVERDUE_SESSION_IDS_SQL

    session = _session(
        graph,
        status,
        idle_seconds=idle_seconds,
        time_to_live=time_to_live,
        time_to_live_used=time_to_live_used,
    )

    assert (session.id in _select_ids(OVERDUE_SESSION_IDS_SQL)) is picked


def _request(
    session,
    status: str,
    decided_seconds_ago: int | None,
    resume_attempts: int = 0,
    interrupt_id: str | None = None,
):
    from tables.models import ApprovalRequest

    return ApprovalRequest.objects.create(
        session=session,
        interrupt_id=interrupt_id or f"interrupt-{session.id}",
        runtime_node_name="Refund approval #1 #1",
        message="Approve the refund?",
        status=status,
        decided_at=(
            None
            if decided_seconds_ago is None
            else timezone.now() - timedelta(seconds=decided_seconds_ago)
        ),
        resume_attempts=resume_attempts,
    )


def _decided_request(
    graph, session_status: str, status: str, decided_seconds_ago: int, resume_attempts: int = 0
):
    session = Session.objects.create(graph=graph, status=session_status)
    return _request(session, status, decided_seconds_ago, resume_attempts)


@pytest.mark.parametrize(
    ("session_status", "request_status", "decided_seconds_ago", "resume_attempts", "picked"),
    [
        pytest.param("pending", "approved", 61, 0, True, id="decided-61s-ago-is-retried"),
        pytest.param("pending", "rejected", 61, 0, True, id="rejected-is-retried-too"),
        pytest.param("pending", "answered", 61, 0, True, id="answered-is-retried-too"),
        pytest.param("pending", "approved", 10, 0, False, id="decided-10s-ago-is-not-yet"),
        pytest.param("pending", "cancelled", 61, 0, False, id="cancelled-is-never-resumed"),
        pytest.param("run", "approved", 61, 0, False, id="crew-already-took-it"),
        # Each wait is one period longer than the one before it: retries are due 60, 180,
        # 360, 600 and 900 s after the decision.
        pytest.param("pending", "approved", 121, 1, False, id="second-retry-not-before-180s"),
        pytest.param("pending", "approved", 181, 1, True, id="second-retry-after-180s"),
        pytest.param("pending", "approved", 899, 4, False, id="fifth-retry-not-before-900s"),
        pytest.param("pending", "approved", 901, 4, True, id="fifth-retry-after-900s"),
    ],
)
def test_the_resume_retry_query_finds_resumes_crew_never_picked_up(
    graph, session_status, request_status, decided_seconds_ago, resume_attempts, picked
):
    from src.shared.session_sweep_queries import REQUESTS_TO_RETRY_SQL

    request = _decided_request(
        graph, session_status, request_status, decided_seconds_ago, resume_attempts
    )

    found = _select_ids(REQUESTS_TO_RETRY_SQL, retry_after_seconds=RETRY_AFTER_SECONDS)

    assert (request.id in found) is picked


@pytest.mark.parametrize(
    ("request_status", "deadline_in_seconds", "picked"),
    [
        pytest.param("pending", -60, True, id="pending-past-its-deadline"),
        pytest.param("pending", 3600, False, id="pending-deadline-in-the-future"),
        pytest.param("pending", None, False, id="pending-without-a-deadline"),
        pytest.param("approved", -60, False, id="decided"),
        pytest.param("timed_out", -60, False, id="timed-out-already"),
        pytest.param("cancelled", -60, False, id="cancelled"),
    ],
)
def test_the_expiry_query_finds_only_pending_requests_past_their_deadline(
    graph, request_status, deadline_in_seconds, picked
):
    from src.shared.session_sweep_queries import EXPIRED_REQUESTS_SQL
    from tables.models import ApprovalRequest

    session = Session.objects.create(graph=graph, status=Session.SessionStatus.WAIT_FOR_USER)
    request = _request(session, request_status, None if request_status == "pending" else 60)
    ApprovalRequest.objects.filter(pk=request.pk).update(
        expires_at=(
            None
            if deadline_in_seconds is None
            else timezone.now() + timedelta(seconds=deadline_in_seconds)
        )
    )

    found = _select_ids(EXPIRED_REQUESTS_SQL)

    assert (request.id in found) is picked


@pytest.mark.parametrize(
    ("newer_status", "newer_decided_seconds_ago"),
    [
        pytest.param("pending", None, id="newer-request-still-open"),
        pytest.param("approved", 10, id="newer-request-decided-recently"),
    ],
)
def test_the_resume_retry_query_ignores_an_older_request_of_a_session_that_paused_again(
    graph, newer_status, newer_decided_seconds_ago
):
    from src.shared.session_sweep_queries import REQUESTS_TO_RETRY_SQL

    session = Session.objects.create(graph=graph, status=Session.SessionStatus.PENDING)
    older = _request(session, "approved", 3600, interrupt_id="interrupt-first")
    newer = _request(
        session, newer_status, newer_decided_seconds_ago, interrupt_id="interrupt-second"
    )

    found = _select_ids(REQUESTS_TO_RETRY_SQL, retry_after_seconds=RETRY_AFTER_SECONDS)

    assert older.id not in found
    assert newer.id not in found
