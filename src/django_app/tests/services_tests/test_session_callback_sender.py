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
    sign,
)
from tests.fixtures import *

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
