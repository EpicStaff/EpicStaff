import pytest
from django.conf import settings

from tables.models.graph_models import Graph
from tables.models.session_models import Session
from tables.services.session_manager_service import SessionManagerService
from tests.human_approval_helpers import (
    add_human_node,
    api_key_client,
    connect,
    flow_with_start,
    list_requests,
    org_client,
    pause,
    published_on,
    running_session,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def session(default_org):
    graph = Graph.objects.create(name="stop-running-session", org=default_org)
    return Session.objects.create(
        graph=graph, status=Session.SessionStatus.RUN, variables={}
    )


def _stub_publish_stop(monkeypatch, received_count: int) -> SessionManagerService:
    session_manager = SessionManagerService()
    monkeypatch.setattr(
        session_manager.redis_service,
        "publish_stop_session",
        lambda session_id: received_count,
    )
    return session_manager


@pytest.mark.django_db
def test_stop_received_by_crew_leaves_status_to_crew(session, monkeypatch):
    session_manager = _stub_publish_stop(monkeypatch, received_count=1)

    session_manager.stop_running_session(session=session)

    session.refresh_from_db()
    assert session.status == Session.SessionStatus.RUN


@pytest.mark.django_db
def test_stop_no_crew_received_marks_session_error(session, monkeypatch):
    session_manager = _stub_publish_stop(monkeypatch, received_count=0)

    session_manager.stop_running_session(session=session)

    session.refresh_from_db()
    assert session.status == Session.SessionStatus.ERROR
    assert session.finished_at is not None


@pytest.mark.django_db
def test_stopping_a_waiting_session_cancels_its_request_without_asking_crew(
    acme, admin_acme, member_only, issue_api_key, redis_client_mock, django_capture_on_commit_callbacks
):
    from tables.models import SessionCheckpoint

    graph, start = flow_with_start(acme, "Refunds")
    node = add_human_node(org_client(admin_acme, acme), graph, approver_user_ids=[member_only.id])
    connect(graph, start.id, node["id"])
    waiting = running_session(graph)
    raw_key, _ = issue_api_key(user=None, name="crew")
    assert pause(api_key_client(raw_key), waiting.id, node["id"]).status_code == 201
    redis_client_mock.publish.reset_mock()

    with django_capture_on_commit_callbacks(execute=True):
        response = org_client(admin_acme, acme).post(f"/api/sessions/{waiting.id}/stop/")

    assert response.status_code == 204, response.content
    waiting.refresh_from_db()
    assert waiting.status == Session.SessionStatus.STOP
    assert waiting.status_data["reason"] == "Stopped while waiting for approval"
    (request,) = list_requests(org_client(member_only, acme), "decided").data["results"]
    assert request["status"] == "cancelled"
    assert request["decided_at"]
    assert request["decided_by_display"] is None
    assert not SessionCheckpoint.objects.filter(session=waiting).exists()
    assert published_on(redis_client_mock, settings.STOP_SESSION_CHANNEL) == []
    assert published_on(redis_client_mock, settings.SESSION_SCHEMA_CHANNEL) == []


@pytest.mark.django_db
@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_stopping_a_decided_session_crew_has_not_picked_up_stops_it_for_good(
    acme,
    admin_acme,
    member_only,
    issue_api_key,
    redis_client_mock,
    settings,
    django_capture_on_commit_callbacks,
    decision,
):
    from datetime import timedelta

    from django.utils import timezone

    from tables.models import ApprovalRequest
    from tables.services.approvals.resume_retry_service import ResumeRetryService
    from tests.human_approval_helpers import approval_flow, decide, request_id_of, waiting_session

    settings.SESSION_RESUME_RETRY_AFTER_SECONDS = 60
    graph, node = approval_flow(acme, admin_acme, "Refunds", [member_only])
    raw_key, _ = issue_api_key(user=None, name="crew")
    session = waiting_session(api_key_client(raw_key), graph, node)
    approver = org_client(member_only, acme)
    request_id = request_id_of(approver, session)
    with django_capture_on_commit_callbacks(execute=True):
        assert decide(approver, request_id, decision).status_code == 200
    # The resume never reached crew: the session is still `pending`.
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.PENDING

    with django_capture_on_commit_callbacks(execute=True):
        response = org_client(admin_acme, acme).post(f"/api/sessions/{session.id}/stop/")

    assert response.status_code == 204, response.content
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.STOP

    # Manager's sweep still finds the request due and asks for a retry.
    ApprovalRequest.objects.filter(pk=request_id).update(
        decided_at=timezone.now() - timedelta(hours=2)
    )
    redis_client_mock.publish.reset_mock()
    with django_capture_on_commit_callbacks(execute=True):
        ResumeRetryService().retry(request_id)

    assert published_on(redis_client_mock, settings.SESSION_SCHEMA_CHANNEL) == []
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.STOP


@pytest.mark.django_db
def test_a_stop_that_loaded_the_session_before_a_decision_committed_still_stops_the_resume(
    acme, admin_acme, member_only, issue_api_key, monkeypatch
):
    from tests.human_approval_helpers import approval_flow, decide, request_id_of, waiting_session

    graph, node = approval_flow(acme, admin_acme, "Refunds", [member_only])
    raw_key, _ = issue_api_key(user=None, name="crew")
    session = waiting_session(api_key_client(raw_key), graph, node)
    # The stop request read the session while it still waited for approval...
    loaded_by_the_stop = Session.objects.get(pk=session.pk)
    approver = org_client(member_only, acme)
    # ...then the decision committed: the session now waits for crew to resume it.
    assert decide(approver, request_id_of(approver, session), "approved").status_code == 200
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.PENDING
    # Crew has not picked the resume up, so no crew instance takes the stop.
    session_manager = _stub_publish_stop(monkeypatch, received_count=0)

    session_manager.stop_running_session(session=loaded_by_the_stop)

    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.STOP
