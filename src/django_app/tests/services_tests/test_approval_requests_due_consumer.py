"""Django re-publishes a resume that crew never picked up, and gives up after five tries.

Manager adds a `resume_retry` entry to the `approval.requests_due` stream when a session
stays `pending` too long after its request was decided. The stream and the group names are
the Contract's, written out here so the test reads what manager writes.
"""

from datetime import timedelta

import fakeredis
import pytest
from django.utils import timezone

from tables.models import Session
from tests.human_approval_helpers import (
    api_key_client,
    approval_flow,
    decide,
    org_client,
    published_session_payloads,
    request_id_of,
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
