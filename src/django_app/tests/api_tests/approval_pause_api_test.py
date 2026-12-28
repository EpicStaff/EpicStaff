"""Contract of the internal endpoint crew calls when a session reaches a Human approval node."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from django.utils import timezone
from rest_framework import status

from tables.models import Session, SessionCallback
from tests.human_approval_helpers import (
    CHECKPOINT,
    MESSAGE,
    OPTIONS,
    add_human_node,
    api_key_client,
    choices_form,
    flow_with_start,
    list_requests,
    notice_of,
    org_client,
    pause,
    published_on,
    register_chat_callback,
    running_session,
)

NOTICE_CONTRACT = json.loads(
    (
        Path(__file__).resolve().parents[1] / "contracts" / "session_callback_notice_contract.json"
    ).read_text(encoding="utf-8")
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def system_client(issue_api_key):
    raw_key, _ = issue_api_key(user=None, name="crew")
    return api_key_client(raw_key)


@pytest.fixture
def approval_flow(acme, admin_acme, member_only):
    graph, _ = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme),
        graph,
        approver_user_ids=[admin_acme.id, member_only.id],
    )
    return graph, node


def _approval_requests(session):
    from tables.models import ApprovalRequest

    return list(ApprovalRequest.objects.filter(session=session))


@pytest.mark.django_db
def test_a_pause_stores_the_request_and_the_checkpoint_and_the_session_waits(
    system_client,
    approval_flow,
    admin_acme,
    member_only,
    redis_client_mock,
    django_capture_on_commit_callbacks,
):
    from tables.models import ApprovalRecipient, SessionCheckpoint

    graph, node = approval_flow
    session = running_session(graph)

    with django_capture_on_commit_callbacks(execute=True):
        response = pause(system_client, session.id, node["id"])

    assert response.status_code == status.HTTP_201_CREATED, response.content
    session.refresh_from_db()
    assert session.status == Session.SessionStatus.WAIT_FOR_USER
    (request,) = _approval_requests(session)
    assert request.status == "pending"
    assert request.message == MESSAGE
    recipients = ApprovalRecipient.objects.filter(request=request)
    assert sorted(r.user_id for r in recipients) == sorted(
        [admin_acme.id, member_only.id]
    )
    stored = SessionCheckpoint.objects.get(session=session).encrypted_data
    assert CHECKPOINT not in stored
    statuses = published_on(redis_client_mock, f"session:update:{session.id}:status")
    assert [message["status"] for message in statuses] == ["wait_for_user"]


def _running_since(session, seconds_ago: int) -> None:
    # Crew moves the session to `run` with an .update(), which stamps status_updated_at.
    Session.objects.filter(pk=session.pk).update(
        status=Session.SessionStatus.RUN,
        status_updated_at=timezone.now() - timedelta(seconds=seconds_ago),
    )


@pytest.mark.django_db
def test_each_pause_adds_its_running_stretch_to_the_time_to_live_used(
    system_client, approval_flow, redis_client_mock
):
    graph, node = approval_flow
    session = running_session(graph, time_to_live=3600)
    _running_since(session, seconds_ago=40 * 60)

    first = pause(system_client, session.id, node["id"])

    assert first.status_code == status.HTTP_201_CREATED, first.content
    session.refresh_from_db()
    assert session.time_to_live_used == 2400

    # Resumed, the session runs 10 more minutes and reaches the node again. The wait for the
    # approver in between is not counted.
    _running_since(session, seconds_ago=10 * 60)

    second = pause(system_client, session.id, node["id"], interrupt_id="interrupt-2")

    assert second.status_code == status.HTTP_201_CREATED, second.content
    session.refresh_from_db()
    assert session.time_to_live_used == 3000


def _replayed(system_client, session, node, request, issue_api_key, settings):
    pause(system_client, session.id, node["id"])
    return pause(system_client, session.id, node["id"])


def _session_stopped_meanwhile(system_client, session, node, request, issue_api_key, settings):
    Session.objects.filter(pk=session.pk).update(status=Session.SessionStatus.STOP)
    return pause(system_client, session.id, node["id"])


def _user_api_key(system_client, session, node, request, issue_api_key, settings):
    raw_key, _ = issue_api_key(user=request.getfixturevalue("admin_acme"), name="user")
    return pause(api_key_client(raw_key), session.id, node["id"])


def _session_still_pending(system_client, session, node, request, issue_api_key, settings):
    # Crew reached the node before its `run` status was stored.
    Session.objects.filter(pk=session.pk).update(status=Session.SessionStatus.PENDING)
    return pause(system_client, session.id, node["id"])


def _checkpoint_over_the_limit(system_client, session, node, request, issue_api_key, settings):
    settings.SESSION_CHECKPOINT_MAX_BYTES = 1024
    return pause(system_client, session.id, node["id"], checkpoint="A" * 4096)


# Django's own request body limit (DATA_UPLOAD_MAX_MEMORY_SIZE) defaults to 2.5 MB.
_THREE_MEGABYTES = 3 * 1024 * 1024


def _body_over_djangos_limit_below_the_checkpoint_limit(
    system_client, session, node, request, issue_api_key, settings
):
    settings.SESSION_CHECKPOINT_MAX_BYTES = 25 * 1024 * 1024
    return pause(system_client, session.id, node["id"], checkpoint="A" * _THREE_MEGABYTES)


def _body_over_djangos_limit_and_the_checkpoint_limit(
    system_client, session, node, request, issue_api_key, settings
):
    settings.SESSION_CHECKPOINT_MAX_BYTES = 2 * _THREE_MEGABYTES
    return pause(system_client, session.id, node["id"], checkpoint="A" * 3 * _THREE_MEGABYTES)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("send", "expected_status", "expected_code", "expected_requests", "expected_session_status"),
    [
        pytest.param(_replayed, 200, None, 1, "wait_for_user", id="same-interrupt-again"),
        pytest.param(
            _session_still_pending, 201, None, 1, "wait_for_user", id="run-status-not-stored-yet"
        ),
        pytest.param(
            _session_stopped_meanwhile, 409, "session_not_running", 0, "stop", id="stopped"
        ),
        pytest.param(_user_api_key, 403, None, 0, "run", id="user-api-key"),
        pytest.param(
            _checkpoint_over_the_limit, 413, "checkpoint_too_large", 0, "run", id="too-large"
        ),
        pytest.param(
            _body_over_djangos_limit_below_the_checkpoint_limit,
            201,
            None,
            1,
            "wait_for_user",
            id="body-over-2.5-mb-is-stored",
        ),
        pytest.param(
            _body_over_djangos_limit_and_the_checkpoint_limit,
            413,
            "checkpoint_too_large",
            0,
            "run",
            id="body-over-2.5-mb-and-over-the-limit",
        ),
    ],
)
def test_pause_edge_cases(
    request,
    system_client,
    approval_flow,
    issue_api_key,
    settings,
    redis_client_mock,
    send,
    expected_status,
    expected_code,
    expected_requests,
    expected_session_status,
):
    graph, node = approval_flow
    session = running_session(graph)

    response = send(system_client, session, node, request, issue_api_key, settings)

    assert response.status_code == expected_status, response.content[:500]
    if expected_code is not None:
        assert [item["code"] for item in response.json()["errors"]] == [expected_code]
    assert len(_approval_requests(session)) == expected_requests
    session.refresh_from_db()
    assert session.status == expected_session_status


@pytest.mark.django_db
def test_an_open_request_keeps_the_form_the_node_had_at_the_pause(
    system_client, acme, admin_acme, member_only, redis_client_mock
):
    from tables.models import HumanApprovalNode

    graph, _ = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme),
        graph,
        approver_user_ids=[member_only.id],
        **choices_form(allow_multiple=True, allow_other=True),
    )
    session = running_session(graph)
    assert pause(system_client, session.id, node["id"]).status_code == status.HTTP_201_CREATED

    # The node is edited while the request is open.
    HumanApprovalNode.objects.filter(pk=node["id"]).update(
        response_type="text", choices=[], allow_multiple_choices=False, allow_other_answer=False
    )

    (row,) = list_requests(org_client(member_only, acme)).data["results"]
    assert row["session_id"] == session.id
    assert (
        row["response_type"],
        row["choices"],
        row["allow_multiple_choices"],
        row["allow_other_answer"],
    ) == ("choices", OPTIONS, True, True)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("timeout_fields", "expected_wait"),
    [
        pytest.param(
            {"timeout_enabled": True, "timeout_seconds": 3600},
            timedelta(hours=1),
            id="timeout-on-sets-the-deadline",
        ),
        pytest.param({"timeout_enabled": False}, None, id="timeout-off-sets-none"),
    ],
)
def test_a_pause_sets_the_deadline_only_when_the_timeout_is_on(
    system_client, acme, admin_acme, member_only, redis_client_mock, timeout_fields, expected_wait
):
    graph, _ = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme), graph, approver_user_ids=[member_only.id], **timeout_fields
    )
    session = running_session(graph)

    assert pause(system_client, session.id, node["id"]).status_code == status.HTTP_201_CREATED

    (request,) = _approval_requests(session)
    if expected_wait is None:
        assert request.expires_at is None
    else:
        assert request.expires_at == request.created_at + expected_wait


# --- The "session paused" notice for the chat that started the session -----------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "timeout_fields",
    [
        pytest.param({"timeout_enabled": True, "timeout_seconds": 3600}, id="timeout-on"),
        pytest.param({"timeout_enabled": False}, id="timeout-off-expires-at-null"),
    ],
)
def test_a_pause_queues_a_paused_notice_on_the_registered_callback_and_keeps_its_secret(
    system_client, acme, admin_acme, member_only, redis_client_mock, timeout_fields
):
    from tables.models import ApprovalRequest

    graph, _ = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme), graph, approver_user_ids=[member_only.id], **timeout_fields
    )
    session = running_session(graph)
    callback = register_chat_callback(session)
    before = timezone.now()

    assert pause(system_client, session.id, node["id"]).status_code == status.HTTP_201_CREATED

    request = ApprovalRequest.objects.get(session=session)
    notice = notice_of(callback)
    payload = dict(notice.payload)
    assert set(payload) == set(NOTICE_CONTRACT["payload"])
    changed_at = datetime.fromisoformat(payload.pop("changed_at"))
    expires_at = payload.pop("expires_at")
    sequence = payload.pop("sequence")
    assert payload == {"session_id": session.id, "status": "wait_for_user"}
    assert sequence == 1
    assert before <= changed_at <= timezone.now()
    if request.expires_at is None:
        assert expires_at is None
    else:
        assert datetime.fromisoformat(expires_at) == request.expires_at
    assert notice.status == "pending"
    assert notice.next_attempt_at <= timezone.now()
    # The final callback is untouched: its secret still has to sign the session's result.
    stored = SessionCallback.objects.get(pk=callback.pk)
    assert (stored.status, stored.encrypted_secret) == ("registered", callback.encrypted_secret)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "callback_fields",
    [
        pytest.param(None, id="no-callback"),
        pytest.param({"status": "failed", "encrypted_secret": ""}, id="callback-given-up"),
    ],
)
def test_a_pause_queues_no_notice_without_a_registered_callback(
    system_client, approval_flow, redis_client_mock, callback_fields
):
    from tables.models import SessionCallbackNotice

    graph, node = approval_flow
    session = running_session(graph)
    if callback_fields is not None:
        register_chat_callback(session, **callback_fields)

    assert pause(system_client, session.id, node["id"]).status_code == status.HTTP_201_CREATED

    assert not SessionCallbackNotice.objects.exists()


@pytest.mark.django_db
def test_a_second_pause_replaces_the_notice_with_the_next_sequence(
    system_client, acme, admin_acme, member_only, redis_client_mock
):
    from tables.models import ApprovalRequest, SessionCallbackNotice

    graph, _ = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme),
        graph,
        approver_user_ids=[member_only.id],
        timeout_enabled=True,
        timeout_seconds=3600,
    )
    session = running_session(graph)
    callback = register_chat_callback(session)
    assert pause(system_client, session.id, node["id"]).status_code == status.HTTP_201_CREATED
    assert notice_of(callback).payload["sequence"] == 1
    # The first notice reached the chat, and the session ran on to the node again.
    SessionCallbackNotice.objects.update(status="delivered")
    Session.objects.filter(pk=session.pk).update(status=Session.SessionStatus.RUN)

    second = pause(system_client, session.id, node["id"], interrupt_id="interrupt-2")

    assert second.status_code == status.HTTP_201_CREATED, second.content
    notice = notice_of(callback)
    assert SessionCallbackNotice.objects.count() == 1
    assert notice.status == "pending"
    assert notice.payload["sequence"] == 2
    latest = ApprovalRequest.objects.get(session=session, interrupt_id="interrupt-2")
    assert datetime.fromisoformat(notice.payload["expires_at"]) == latest.expires_at


@pytest.fixture
def storage_gateway():
    """The storage server's admin API, the one thing replaced on the revoke path."""
    from unittest import mock

    gateway = mock.AsyncMock()
    with (
        mock.patch(
            "storage_credentials.services.session_credential_service.StorageAdminGateway",
            return_value=gateway,
        ),
        mock.patch(
            "storage_credentials.services.session_credential_service.org_credential_store.get"
        ),
    ):
        yield gateway


@pytest.mark.django_db
def test_a_pause_revokes_only_the_storage_accounts_issued_before_it(
    system_client,
    approval_flow,
    redis_client_mock,
    storage_gateway,
    django_capture_on_commit_callbacks,
):
    from storage_credentials.models import TemporaryStorageAccount

    graph, node = approval_flow
    session = running_session(graph)
    TemporaryStorageAccount.objects.create(session=session, access_key="before-the-pause")

    with django_capture_on_commit_callbacks(execute=False) as after_commit:
        assert pause(system_client, session.id, node["id"]).status_code == 201
    # A quick decision resumed the session, which got a fresh account, before the
    # pause's revoke ran.
    TemporaryStorageAccount.objects.create(session=session, access_key="issued-for-the-resume")
    for callback in after_commit:
        callback()

    revoked = [call.args[0] for call in storage_gateway.delete_service_account.await_args_list]
    assert revoked == ["before-the-pause"]
    assert list(
        TemporaryStorageAccount.objects.filter(session=session).values_list("access_key", flat=True)
    ) == ["issued-for-the-resume"]
