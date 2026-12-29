"""Django re-publishes a resume that crew never picked up, and gives up after five tries; it
times out a request whose deadline passed.

Manager adds a `resume_retry` entry to the `approval.requests_due` stream when a session
stays `pending` too long after its request was decided, and an `expired` entry while a
pending request is past its deadline. The stream and the group names are
the Contract's, written out here so the test reads what manager writes.
"""

from datetime import timedelta

import fakeredis
import pytest
from django.utils import timezone

from tables.models import Session
from tests.human_approval_helpers import (
    add_human_node,
    api_key_client,
    approval_flow,
    connect,
    decide,
    error_items,
    flow_with_start,
    notice_of,
    org_client,
    pause,
    published_session_payloads,
    register_chat_callback,
    request_id_of,
    running_session,
    send_due_callbacks,
    waiting_session,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

STREAM = "approval.requests_due"
GROUP = "django-approval-sweep"
GIVE_UP_REASON = "The session could not be resumed after the decision."

pytestmark = pytest.mark.django_db


@pytest.fixture
def stream_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    yield client
    client.close()


@pytest.fixture
def consumer(stream_redis):
    from tables.services.approvals.requests_due_consumer import ApprovalRequestsDueConsumer

    consumer = ApprovalRequestsDueConsumer(stream_redis, "host-a", sleep=lambda _seconds: None)
    consumer.start()
    return consumer


@pytest.fixture
def system_client(issue_api_key):
    raw_key, _ = issue_api_key(user=None, name="crew")
    return api_key_client(raw_key)


def _retry(stream_redis, consumer, request_id: int, django_capture_on_commit_callbacks) -> None:
    stream_redis.xadd(STREAM, {"request_id": str(request_id), "reason": "resume_retry"})
    with django_capture_on_commit_callbacks(execute=True):
        consumer.process_new(block_milliseconds=None)


def _pending_entries(stream_redis) -> int:
    return stream_redis.xpending(STREAM, GROUP)["pending"]


def _decided_ago(request_id: int, seconds: int) -> None:
    from tables.models import ApprovalRequest

    ApprovalRequest.objects.filter(pk=request_id).update(
        decided_at=timezone.now() - timedelta(seconds=seconds)
    )


@pytest.fixture
def retry_after(settings):
    # Manager's sweep and Django's re-check read the same backoff base.
    settings.SESSION_RESUME_RETRY_AFTER_SECONDS = 60
    return 60


@pytest.fixture
def decided_session(
    system_client, acme, admin_acme, member_only, redis_client_mock, django_capture_on_commit_callbacks
):
    """A session whose request a member approved; its resume never reached crew."""
    graph, node = approval_flow(acme, admin_acme, "Refunds", [member_only])
    session = waiting_session(system_client, graph, node)
    approver = org_client(member_only, acme)
    request_id = request_id_of(approver, session)
    with django_capture_on_commit_callbacks(execute=True):
        assert decide(approver, request_id, "approved").status_code == 200
    redis_client_mock.publish.reset_mock()
    return session, request_id


def test_a_lost_resume_is_published_again_five_times_then_the_session_errors(
    system_client,
    acme,
    admin_acme,
    member_only,
    redis_client_mock,
    stream_redis,
    consumer,
    retry_after,
    django_capture_on_commit_callbacks,
):
    from tables.models import ApprovalRequest

    graph, node = approval_flow(acme, admin_acme, "Refunds", [member_only])
    session = waiting_session(system_client, graph, node)
    approver = org_client(member_only, acme)
    request_id = request_id_of(approver, session)
    with django_capture_on_commit_callbacks(execute=True):
        assert decide(approver, request_id, "approved").status_code == 200
    first_resume = published_session_payloads(redis_client_mock)[-1]
    redis_client_mock.publish.reset_mock()
    # Long enough ago that every retry and the give-up are due (1260 s at 60 s).
    _decided_ago(request_id, seconds=2 * 60 * 60)

    for attempt in range(1, 6):
        _retry(stream_redis, consumer, request_id, django_capture_on_commit_callbacks)
        assert ApprovalRequest.objects.get(pk=request_id).resume_attempts == attempt
        assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.PENDING

    resumes = published_session_payloads(redis_client_mock)
    assert len(resumes) == 5
    assert all(resume["id"] == session.id for resume in resumes)
    assert all(resume["resume"] == first_resume["resume"] for resume in resumes)

    redis_client_mock.publish.reset_mock()
    _retry(stream_redis, consumer, request_id, django_capture_on_commit_callbacks)

    session.refresh_from_db()
    assert session.status == Session.SessionStatus.ERROR
    assert session.status_data["reason"] == GIVE_UP_REASON
    assert published_session_payloads(redis_client_mock) == []
    assert _pending_entries(stream_redis) == 0


def test_a_cancelled_request_is_never_resumed(
    system_client,
    acme,
    admin_acme,
    member_only,
    redis_client_mock,
    stream_redis,
    consumer,
    django_capture_on_commit_callbacks,
):
    graph, node = approval_flow(acme, admin_acme, "Refunds", [member_only])
    session = waiting_session(system_client, graph, node)
    request_id = request_id_of(org_client(member_only, acme), session)
    stopped = org_client(admin_acme, acme).post(f"/api/sessions/{session.id}/stop/")
    assert stopped.status_code == 204, stopped.content
    redis_client_mock.publish.reset_mock()

    _retry(stream_redis, consumer, request_id, django_capture_on_commit_callbacks)

    assert published_session_payloads(redis_client_mock) == []
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.STOP
    assert _pending_entries(stream_redis) == 0


@pytest.mark.parametrize(
    ("decided_seconds_ago", "entries", "expected_resumes"),
    [
        # Attempt 1 is due 60 s after the decision, attempt 2 only at 180 s: the second
        # entry (a sweep that ran again before the first retry was counted) is not due.
        pytest.param(61, 2, 1, id="two-entries-back-to-back-resume-once"),
        pytest.param(10, 1, 0, id="entry-before-the-first-retry-is-due"),
    ],
)
def test_a_retry_is_sent_only_when_it_is_due(
    decided_session,
    retry_after,
    redis_client_mock,
    stream_redis,
    consumer,
    django_capture_on_commit_callbacks,
    decided_seconds_ago,
    entries,
    expected_resumes,
):
    from tables.models import ApprovalRequest

    session, request_id = decided_session
    _decided_ago(request_id, seconds=decided_seconds_ago)

    for _ in range(entries):
        _retry(stream_redis, consumer, request_id, django_capture_on_commit_callbacks)

    assert len(published_session_payloads(redis_client_mock)) == expected_resumes
    assert ApprovalRequest.objects.get(pk=request_id).resume_attempts == expected_resumes
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.PENDING


# --- Timeout: manager adds `expired` once a pending request's deadline passed ---------------

TIMEOUT_DECISION = {
    "decision": "timeout",
    "answer": None,
    "other_option_selected": None,
    "comment": None,
    "decided_by": {"kind": "system", "user_id": None},
    "decided_by_display": "Timeout",
}


@pytest.fixture
def sent_events(monkeypatch, settings):
    """The user-action records sent to the auditor; only the sender is replaced."""
    from user_audit import recorder

    settings.USER_AUDIT_TRAIL_ENABLED = True
    events = []

    class RecordingSender:
        def send(self, batch):
            events.extend(batch)

    monkeypatch.setattr(recorder, "get_user_audit_sender", lambda: RecordingSender())
    return events


def _expire(stream_redis, consumer, request_id: int, django_capture_on_commit_callbacks) -> None:
    stream_redis.xadd(STREAM, {"request_id": str(request_id), "reason": "expired"})
    with django_capture_on_commit_callbacks(execute=True):
        consumer.process_new(block_milliseconds=None)


def _deadline_in(request_id: int, seconds: int | None) -> None:
    from tables.models import ApprovalRequest

    ApprovalRequest.objects.filter(pk=request_id).update(
        expires_at=None if seconds is None else timezone.now() + timedelta(seconds=seconds)
    )


@pytest.fixture
def overdue_request(
    system_client, acme, admin_acme, member_only, redis_client_mock, django_capture_on_commit_callbacks
):
    """A session with a 60 s time to live, waiting two hours on a request whose deadline passed."""
    graph, start = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme),
        graph,
        approver_user_ids=[member_only.id],
        timeout_enabled=True,
        timeout_seconds=3600,
    )
    connect(graph, start.id, node["id"])
    session = running_session(graph, time_to_live=60)
    assert pause(system_client, session.id, node["id"]).status_code == 201
    request_id = request_id_of(org_client(member_only, acme), session)
    _deadline_in(request_id, seconds=-60)
    Session.objects.filter(pk=session.pk).update(
        status_updated_at=timezone.now() - timedelta(hours=2)
    )
    redis_client_mock.publish.reset_mock()
    return graph, session, request_id


def test_an_expired_request_times_out_and_resumes_the_session_on_the_timeout_route(
    overdue_request, redis_client_mock, stream_redis, consumer, django_capture_on_commit_callbacks
):
    from tables.models import ApprovalRequest

    _graph, session, request_id = overdue_request

    _expire(stream_redis, consumer, request_id, django_capture_on_commit_callbacks)

    request = ApprovalRequest.objects.get(pk=request_id)
    assert request.status == "timed_out"
    assert request.decided_at is not None
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.PENDING
    (resume,) = published_session_payloads(redis_client_mock)
    assert resume["id"] == session.id
    decision = dict(resume["resume"]["decision"])
    assert decision.pop("decided_at")
    assert decision == TIMEOUT_DECISION
    assert _pending_entries(stream_redis) == 0


def test_a_timeout_drops_the_undelivered_paused_notice_and_sends_the_chat_nothing(
    system_client,
    acme,
    admin_acme,
    member_only,
    redis_client_mock,
    stream_redis,
    consumer,
    django_capture_on_commit_callbacks,
):
    from tables.models import ApprovalRequest, SessionCallback

    graph, start = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme),
        graph,
        approver_user_ids=[member_only.id],
        timeout_enabled=True,
        timeout_seconds=3600,
    )
    connect(graph, start.id, node["id"])
    session = running_session(graph)
    callback = register_chat_callback(session)
    assert pause(system_client, session.id, node["id"]).status_code == 201
    request_id = request_id_of(org_client(member_only, acme), session)
    _deadline_in(request_id, seconds=-60)

    _expire(stream_redis, consumer, request_id, django_capture_on_commit_callbacks)

    assert ApprovalRequest.objects.get(pk=request_id).status == "timed_out"
    assert notice_of(callback).status == "dropped"
    assert send_due_callbacks() == []
    stored = SessionCallback.objects.get(pk=callback.pk)
    assert (stored.status, stored.encrypted_secret) == ("registered", callback.encrypted_secret)


def test_a_timeout_is_recorded_in_the_audit_by_the_system(
    overdue_request,
    acme,
    stream_redis,
    consumer,
    sent_events,
    django_capture_on_commit_callbacks,
):
    graph, _session, request_id = overdue_request

    _expire(stream_redis, consumer, request_id, django_capture_on_commit_callbacks)

    (event,) = sent_events
    assert (
        event.org_id,
        event.actor_user_id,
        event.actor_email,
        event.actor_api_key_name,
        event.action,
        event.target_type,
        event.target_id,
        event.target_name,
        event.parent_type,
        event.parent_id,
        event.parent_name,
    ) == (
        acme.id,
        None,
        "",
        None,
        "timed_out",
        "approval request",
        str(request_id),
        "Refund approval",
        "flow",
        str(graph.id),
        "Refunds",
    )


def _decided_by_a_member(case):
    with case["capture"](execute=True):
        assert decide(case["approver"], case["request_id"], "approved").status_code == 200


def _cancelled_by_a_stop(case):
    stopped = case["editor"].post(f"/api/sessions/{case['session'].id}/stop/")
    assert stopped.status_code == 204, stopped.content


def _deadline_moved_to_the_future(case):
    _deadline_in(case["request_id"], seconds=3600)


def _deadline_removed(case):
    _deadline_in(case["request_id"], seconds=None)


@pytest.mark.parametrize(
    ("before_the_entry", "expected_status", "expected_resumes"),
    [
        # The human won the race: the decision's own resume is the only one.
        pytest.param(_decided_by_a_member, "approved", 1, id="human-decided-first"),
        pytest.param(_cancelled_by_a_stop, "cancelled", 0, id="cancelled"),
        pytest.param(_deadline_moved_to_the_future, "pending", 0, id="deadline-not-passed"),
        pytest.param(_deadline_removed, "pending", 0, id="no-deadline"),
    ],
)
def test_an_expired_entry_for_a_request_that_is_not_overdue_does_nothing(
    overdue_request,
    acme,
    admin_acme,
    member_only,
    redis_client_mock,
    stream_redis,
    consumer,
    sent_events,
    django_capture_on_commit_callbacks,
    before_the_entry,
    expected_status,
    expected_resumes,
):
    from tables.models import ApprovalRequest

    _graph, session, request_id = overdue_request
    before_the_entry(
        {
            "capture": django_capture_on_commit_callbacks,
            "approver": org_client(member_only, acme),
            "editor": org_client(admin_acme, acme),
            "session": session,
            "request_id": request_id,
        }
    )
    sent_events.clear()

    _expire(stream_redis, consumer, request_id, django_capture_on_commit_callbacks)

    assert ApprovalRequest.objects.get(pk=request_id).status == expected_status
    assert len(published_session_payloads(redis_client_mock)) == expected_resumes
    assert [event.action for event in sent_events] == []
    assert _pending_entries(stream_redis) == 0


def test_a_member_deciding_after_the_timeout_gets_already_decided_as_timed_out(
    overdue_request,
    acme,
    member_only,
    redis_client_mock,
    stream_redis,
    consumer,
    django_capture_on_commit_callbacks,
):
    from tables.models import ApprovalRequest

    _graph, _session, request_id = overdue_request
    _expire(stream_redis, consumer, request_id, django_capture_on_commit_callbacks)

    with django_capture_on_commit_callbacks(execute=True):
        response = decide(org_client(member_only, acme), request_id, "approved")

    assert response.status_code == 409, response.content
    (item,) = error_items(response.json())
    assert item["code"] == "already_decided"
    assert item["context"]["status"] == "timed_out"
    assert ApprovalRequest.objects.get(pk=request_id).status == "timed_out"
    assert len(published_session_payloads(redis_client_mock)) == 1
