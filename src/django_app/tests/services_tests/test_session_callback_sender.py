import json
import uuid
from datetime import timedelta

import httpx
import pytest
from django.db import connection
from django.utils import timezone

from tables.models import GraphSessionMessage, Session, SessionCallback, StartNode
from tables.services.secrets import secret_encryption
from tables.services.session_callbacks.service import SessionCallbackService
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec
from tables.services.session_callbacks.sender import (
    MAX_RESULT_WAIT_ATTEMPTS,
    RESULT_WAIT,
    RETRY_DELAYS,
    SessionCallbackSender,
)
from tables.services.session_callbacks.signing import (
    SESSION_ID_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    canonical_body,
    sign,
)
from tests.fixtures import *
from tests.human_approval_helpers import (
    CHAT_CALLBACK_SECRET,
    CHAT_CALLBACK_URL,
    add_human_node,
    api_key_client,
    flow_with_start,
    notice_of,
    org_client,
    pause,
    register_chat_callback,
    running_session,
    send_due_callbacks,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

SECRET = "s" * 32


def _pending(session, status="end", end_node_result="done"):
    now = timezone.now()
    return SessionCallback.objects.create(
        session=session,
        url="http://chat:8000/cb",
        encrypted_secret=secret_encryption.encrypt(text=SECRET).encryptedtext,
        status=SessionCallback.Status.PENDING,
        next_attempt_at=now,
        payload={
            "session_id": session.pk,
            "graph_id": session.graph_id,
            "status": status,
            "end_node_result": end_node_result,
            "token_usage": {"total_tokens": 1},
            "finished_at": now.isoformat(),
        },
    )


class Recorder:
    def __init__(self, status_code=200):
        self.status_code = status_code
        self.requests = []

    def transport(self):
        def handle(request):
            self.requests.append(request)
            return httpx.Response(self.status_code)

        return httpx.MockTransport(handle)


@pytest.mark.django_db
def test_delivers_signed_payload_and_clears_secret(session):
    callback = _pending(session)
    recorder = Recorder(200)
    now = timezone.now()

    attempted = SessionCallbackSender(transport=recorder.transport()).send_due(now)

    callback.refresh_from_db()
    assert attempted == 1
    assert callback.status == SessionCallback.Status.DELIVERED
    assert callback.encrypted_secret == ""
    request = recorder.requests[0]
    body = request.content.decode()
    assert request.url == "http://chat:8000/cb"
    assert request.headers["content-type"] == "application/json"
    assert request.headers[SESSION_ID_HEADER] == str(session.pk)
    timestamp = request.headers[TIMESTAMP_HEADER]
    assert request.headers[SIGNATURE_HEADER] == sign(SECRET, timestamp, body)
    assert json.loads(body)["end_node_result"] == "done"


@pytest.mark.django_db
def test_secret_given_at_run_is_stored_encrypted_and_signs_the_delivery(graph):
    session = _start_session(
        graph,
        callback_url="http://chat:8000/cb",
        callback_secret=SECRET,
    )
    stored = SessionCallback.objects.get(session=session).encrypted_secret
    SessionCallbackService().enqueue(session_id=session.pk, status="error", token_usage={})
    recorder = Recorder(200)

    SessionCallbackSender(transport=recorder.transport()).send_due(timezone.now())

    assert SECRET not in stored
    request = recorder.requests[0]
    timestamp = request.headers[TIMESTAMP_HEADER]
    assert request.headers[SIGNATURE_HEADER] == sign(SECRET, timestamp, request.content.decode())


@pytest.mark.django_db
def test_pass_delivers_a_stale_registered_row_of_a_finished_session(session):
    SessionCallback.objects.create(
        session=session,
        url="http://chat:8000/cb",
        encrypted_secret=secret_encryption.encrypt(text=SECRET).encryptedtext,
    )
    Session.objects.filter(pk=session.pk).update(
        status=Session.SessionStatus.ERROR,
        time_to_live=60,
        status_updated_at=timezone.now() - timedelta(days=1),
    )
    recorder = Recorder(200)

    # Enqueue stamps real time, so selection looks ahead instead of faking the clock.
    SessionCallbackSender(transport=recorder.transport()).send_due(
        timezone.now() + timedelta(seconds=1)
    )

    callback = SessionCallback.objects.get(session=session)
    assert callback.status == SessionCallback.Status.DELIVERED
    assert json.loads(recorder.requests[0].content)["status"] == "error"


@pytest.mark.django_db
def test_undecryptable_secret_fails_on_the_first_pass(session):
    callback = _pending(session)
    SessionCallback.objects.filter(pk=callback.pk).update(encrypted_secret="not-a-fernet-token")
    recorder = Recorder(200)

    SessionCallbackSender(transport=recorder.transport()).send_due(timezone.now())

    callback.refresh_from_db()
    assert recorder.requests == []
    assert callback.status == SessionCallback.Status.FAILED
    assert callback.encrypted_secret == ""


def _refuse(request):
    raise httpx.ConnectError("refused")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "transport",
    [Recorder(500).transport(), httpx.MockTransport(_refuse)],
    ids=["http-500", "connection-error"],
)
def test_failure_schedules_first_retry(session, transport):
    callback = _pending(session)
    now = timezone.now()

    SessionCallbackSender(transport=transport).send_due(now)

    callback.refresh_from_db()
    assert callback.status == SessionCallback.Status.PENDING
    assert callback.attempts == 1
    assert now + RETRY_DELAYS[0] <= callback.next_attempt_at <= timezone.now() + RETRY_DELAYS[0]
    assert callback.last_error
    assert callback.encrypted_secret != ""


@pytest.mark.django_db
def test_last_retry_marks_failed(session):
    callback = _pending(session)
    callback.attempts = len(RETRY_DELAYS)
    callback.save()
    now = timezone.now()

    SessionCallbackSender(transport=Recorder(503).transport()).send_due(now)

    callback.refresh_from_db()
    assert callback.status == SessionCallback.Status.FAILED
    assert callback.attempts == len(RETRY_DELAYS) + 1


@pytest.mark.django_db
def test_not_due_rows_are_skipped(session):
    callback = _pending(session)
    callback.next_attempt_at = timezone.now() + timedelta(minutes=5)
    callback.save()
    recorder = Recorder(200)

    attempted = SessionCallbackSender(transport=recorder.transport()).send_due(timezone.now())

    assert attempted == 0
    assert recorder.requests == []


@pytest.mark.django_db
def test_end_without_result_waits_then_sends_null(session):
    callback = _pending(session, status="end", end_node_result=None)
    recorder = Recorder(200)
    sender = SessionCallbackSender(transport=recorder.transport())
    now = timezone.now()

    # `_attempt` stamps real time, so selection looks ahead instead of faking the clock.
    later = now + timedelta(hours=1)
    for attempt in range(MAX_RESULT_WAIT_ATTEMPTS):
        sender.send_due(later)
        callback.refresh_from_db()
        assert recorder.requests == [], f"sent too early on wait {attempt}"
        assert callback.status == SessionCallback.Status.PENDING
        assert now + RESULT_WAIT <= callback.next_attempt_at <= timezone.now() + RESULT_WAIT

    sender.send_due(later)

    callback.refresh_from_db()
    assert callback.status == SessionCallback.Status.DELIVERED
    assert json.loads(recorder.requests[0].content)["end_node_result"] is None


@pytest.mark.django_db
def test_end_without_result_picks_up_late_graph_end(session):
    callback = _pending(session, status="end", end_node_result=None)
    recorder = Recorder(200)
    sender = SessionCallbackSender(transport=recorder.transport())
    now = timezone.now()

    sender.send_due(now)
    GraphSessionMessage.objects.create(
        session=session,
        created_at=now,
        name="__end_node__",
        execution_order=1,
        message_data={"message_type": "graph_end", "end_node_result": {"reply": "late"}},
        uuid=uuid.uuid4(),
    )
    sender.send_due(now + timedelta(hours=1))

    callback.refresh_from_db()
    assert callback.status == SessionCallback.Status.DELIVERED
    assert json.loads(recorder.requests[0].content)["end_node_result"] == {"reply": "late"}


# Transactional: the transport runs in a pool thread with its own connection, which
# cannot see rows from an uncommitted test transaction.
@pytest.mark.django_db(transaction=True)
def test_row_deleted_mid_send_does_not_crash(session):
    callback = _pending(session)

    def delete_then_ok(request):
        try:
            SessionCallback.objects.filter(pk=callback.pk).delete()
        finally:
            connection.close()
        return httpx.Response(200)

    attempted = SessionCallbackSender(transport=httpx.MockTransport(delete_then_ok)).send_due(timezone.now())

    assert attempted == 1
    assert not SessionCallback.objects.filter(pk=callback.pk).exists()


def _start_session(graph, **options):
    return SessionManagerService().create_session(
        graph,
        start_node=StartNode.objects.get_or_create(graph=graph, defaults={"variables": {}})[0],
        trigger=TriggerSpec.manual(),
        **options,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "bad_url",
    ["http://chat:abc/cb", "http://chat:8000/crash"],
    ids=["invalid-url", "transport-raises"],
)
def test_crashing_row_is_recorded_and_the_other_rows_still_sent(session, graph, bad_url):
    bad = _pending(session)
    SessionCallback.objects.filter(pk=bad.pk).update(url=bad_url)
    good = [_pending(_start_session(graph)) for _ in range(2)]

    def crash_one(request):
        if request.url.path == "/crash":
            raise RuntimeError("transport bug")
        return httpx.Response(200)

    attempted = SessionCallbackSender(transport=httpx.MockTransport(crash_one)).send_due(
        timezone.now()
    )

    bad.refresh_from_db()
    assert attempted == 3
    assert bad.status == SessionCallback.Status.PENDING
    assert bad.attempts == 1
    for callback in good:
        callback.refresh_from_db()
        assert callback.status == SessionCallback.Status.DELIVERED


@pytest.mark.django_db
def test_row_waiting_for_result_does_not_block_the_others(session, graph):
    waiting = _pending(session, status="end", end_node_result=None)
    ready = _pending(_start_session(graph))
    recorder = Recorder(200)
    now = timezone.now()

    attempted = SessionCallbackSender(transport=recorder.transport()).send_due(now)

    waiting.refresh_from_db()
    ready.refresh_from_db()
    assert attempted == 2
    assert ready.status == SessionCallback.Status.DELIVERED
    assert waiting.status == SessionCallback.Status.PENDING
    assert waiting.attempts == 0
    assert waiting.next_attempt_at >= now + RESULT_WAIT
    assert [request.headers[SESSION_ID_HEADER] for request in recorder.requests] == [
        str(ready.session_id)
    ]


# --- The "session paused" notice --------------------------------------------------------------
# The notice is queued by a real pause through crew's endpoint; only the chat is faked.

NOTICE_KEYS = {"session_id", "status", "sequence", "changed_at", "expires_at"}


@pytest.fixture
def paused(issue_api_key, acme, admin_acme, member_only, redis_client_mock):
    """Factory: a session with the chat's registered callback, paused at a Human approval node.

    Returns the session and its callback.
    """
    raw_key, _ = issue_api_key(user=None, name="crew")
    crew = api_key_client(raw_key)

    def _make(**timeout_fields):
        graph, _ = flow_with_start(acme, "Refunds")
        node = add_human_node(
            org_client(admin_acme, acme),
            graph,
            approver_user_ids=[member_only.id],
            **timeout_fields,
        )
        session = running_session(graph)
        callback = register_chat_callback(session)
        assert pause(crew, session.id, node["id"]).status_code == 201
        return session, callback

    return _make


def _assert_signed(request):
    timestamp = request.headers[TIMESTAMP_HEADER]
    assert request.headers["content-type"] == "application/json"
    assert request.headers[SIGNATURE_HEADER] == sign(
        CHAT_CALLBACK_SECRET, timestamp, request.content.decode()
    )


def _assert_final_untouched(callback):
    stored = SessionCallback.objects.get(pk=callback.pk)
    assert (stored.status, stored.encrypted_secret, stored.attempts) == (
        SessionCallback.Status.REGISTERED,
        callback.encrypted_secret,
        0,
    )


@pytest.mark.django_db
def test_a_paused_notice_is_signed_like_the_final_and_the_final_still_goes_out(paused):
    session, callback = paused(timeout_enabled=True, timeout_seconds=3600)

    (sent,) = send_due_callbacks()

    body = sent.content.decode()
    assert str(sent.url) == CHAT_CALLBACK_URL
    assert sent.headers[SESSION_ID_HEADER] == str(session.pk)
    _assert_signed(sent)
    payload = json.loads(body)
    assert set(payload) == NOTICE_KEYS
    assert (payload["session_id"], payload["status"]) == (session.pk, "wait_for_user")
    assert body == canonical_body(payload)
    assert notice_of(callback).status == "delivered"
    _assert_final_untouched(callback)

    SessionCallbackService().enqueue(session_id=session.pk, status="error", token_usage={})
    (final,) = send_due_callbacks(timezone.now() + timedelta(seconds=1))

    _assert_signed(final)
    assert json.loads(final.content)["status"] == "error"
    assert SessionCallback.objects.get(pk=callback.pk).status == SessionCallback.Status.DELIVERED


def _final_queued(session, callback):
    SessionCallbackService().enqueue(session_id=session.pk, status="error", token_usage={})


def _final_already_delivered(session, callback):
    SessionCallback.objects.filter(pk=callback.pk).update(
        status=SessionCallback.Status.DELIVERED, encrypted_secret=""
    )


def _final_given_up(session, callback):
    SessionCallback.objects.filter(pk=callback.pk).update(
        status=SessionCallback.Status.FAILED, encrypted_secret=""
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("before_the_pass", "expected_sent"),
    [
        pytest.param(_final_queued, ["error"], id="final-queued-goes-alone"),
        pytest.param(_final_already_delivered, [], id="final-delivered-secret-cleared"),
        pytest.param(_final_given_up, [], id="final-given-up-secret-cleared"),
    ],
)
def test_the_final_wins_over_a_pending_notice(paused, before_the_pass, expected_sent):
    session, callback = paused(timeout_enabled=True, timeout_seconds=3600)

    before_the_pass(session, callback)
    sent = send_due_callbacks(timezone.now() + timedelta(seconds=1))

    assert [json.loads(request.content)["status"] for request in sent] == expected_sent
    assert notice_of(callback).status == "dropped"


@pytest.mark.django_db
def test_a_failing_notice_is_retried_after_1s_5s_30s_2m_10m_then_failed(paused):
    _session, callback = paused(timeout_enabled=False)
    delays = [
        timedelta(seconds=1),
        timedelta(seconds=5),
        timedelta(seconds=30),
        timedelta(minutes=2),
        timedelta(minutes=10),
    ]

    for attempt, delay in enumerate(delays, start=1):
        before = timezone.now()
        # Attempts stamp real time, so selection looks ahead instead of faking the clock.
        sent = send_due_callbacks(timezone.now() + timedelta(hours=1), status_code=503)
        notice = notice_of(callback)
        assert (len(sent), notice.status, notice.attempts) == (1, "pending", attempt)
        assert before + delay <= notice.next_attempt_at <= timezone.now() + delay
        assert notice.last_error

    sent = send_due_callbacks(timezone.now() + timedelta(hours=1), status_code=503)

    notice = notice_of(callback)
    assert (len(sent), notice.status, notice.attempts) == (1, "failed", 6)
    _assert_final_untouched(callback)


@pytest.mark.django_db
def test_a_notice_past_its_expires_at_is_dropped_unsent(paused):
    from tables.models import ApprovalRequest, SessionCallbackNotice

    session, callback = paused(timeout_enabled=True, timeout_seconds=3600)
    notice = notice_of(callback)
    expired = timezone.now() - timedelta(minutes=1)
    # The request's deadline passed before the chat could be told of the pause.
    ApprovalRequest.objects.filter(session=session).update(expires_at=expired)
    SessionCallbackNotice.objects.filter(pk=notice.pk).update(
        payload={**notice.payload, "expires_at": expired.isoformat()}
    )

    assert send_due_callbacks() == []

    assert notice_of(callback).status == "dropped"
    _assert_final_untouched(callback)
