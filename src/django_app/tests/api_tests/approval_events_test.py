"""Live updates for the Approvals page: what each approver is told over Redis, and their stream.

Django publishes one message per approver on `approval_requests:org:<org>:user:<user>`
when a request opens or closes; the per-user SSE stream relays the caller's own channel
as `approval` events. The channel name and the payload are written out here as the stream
subscribes to them and the Approvals page reads them.
"""

import asyncio
import json

import fakeredis
import pytest
import redis
from django.test import Client, RequestFactory
from django.urls import resolve, reverse

from rbac.identity.tickets import sse_ticket_service
from rbac.models import OrganizationUser
from tables.models import ApprovalRequest
from tables.services import redis_pubsub
from tables.utils import mixins as sse_mixins
from tests.human_approval_helpers import (
    TEXT_FORM,
    add_human_node,
    answer,
    api_key_client,
    approval_flow,
    connect,
    flow_with_start,
    org_client,
    pause,
    published_session_payloads,
    request_id_of,
    running_session,
    waiting_session,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

CHANNEL_PREFIX = "approval_requests:"
DUE_STREAM = "approval.requests_due"


def channel(org, user) -> str:
    return f"approval_requests:org:{org.id}:user:{user.id}"


def _publish_arguments(call) -> tuple[str, str]:
    arguments = list(call.args) + [call.kwargs.get(name) for name in ("channel", "message")]
    return arguments[0], arguments[1]


def approval_events(redis_client_mock) -> dict[str, list[dict]]:
    """Every approval event published through the mocked Redis client, by channel."""
    events: dict[str, list[dict]] = {}
    for call in redis_client_mock.publish.call_args_list:
        published_channel, message = _publish_arguments(call)
        if isinstance(published_channel, bytes):
            published_channel = published_channel.decode()
        if str(published_channel).startswith(CHANNEL_PREFIX):
            events.setdefault(published_channel, []).append(json.loads(message))
    return events


def closed(request_id: int, status: str, decided_by_display: str | None) -> dict:
    return {
        "request_id": request_id,
        "event": "closed",
        "status": status,
        "decided_by_display": decided_by_display,
    }


@pytest.fixture
def system_client(issue_api_key):
    raw_key, _ = issue_api_key(user=None, name="crew")
    return api_key_client(raw_key)


@pytest.fixture
def names(admin_acme, member_only):
    for user, name in ((admin_acme, "Zoe Admin"), (member_only, "Mia Member")):
        user.display_name = name
        user.save(update_fields=["display_name"])


@pytest.fixture
def two_approvers(acme, admin_acme, member_only, names):
    """A flow whose Human approval node lists both Acme users; the editor is the admin."""
    return approval_flow(acme, admin_acme, "Refunds", [admin_acme, member_only])


# --- Opened: a pause ------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_pause_tells_each_approver_the_request_opened_after_the_commit_and_a_crew_retry_tells_nobody(
    system_client,
    acme,
    admin_acme,
    member_only,
    two_approvers,
    redis_client_mock,
    django_capture_on_commit_callbacks,
):
    graph, node = two_approvers
    session = running_session(graph)

    # An approver told before the commit would read a list that does not show the request yet.
    with django_capture_on_commit_callbacks(execute=False) as after_commit:
        assert pause(system_client, session.id, node["id"]).status_code == 201
    assert approval_events(redis_client_mock) == {}
    for callback in after_commit:
        callback()

    request_id = ApprovalRequest.objects.get(session=session).pk
    opened = {
        "request_id": request_id,
        "event": "opened",
        "status": "pending",
        "decided_by_display": None,
    }
    assert approval_events(redis_client_mock) == {
        channel(acme, admin_acme): [opened],
        channel(acme, member_only): [opened],
    }

    redis_client_mock.publish.reset_mock()
    with django_capture_on_commit_callbacks(execute=True):
        assert pause(system_client, session.id, node["id"]).status_code == 200

    assert approval_events(redis_client_mock) == {}


# --- Closed: a decision or a timeout --------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("form", "body", "expected_status"),
    [
        pytest.param({}, {"decision": "approved"}, "approved", id="approved"),
        pytest.param({}, {"decision": "rejected"}, "rejected", id="rejected"),
        pytest.param(TEXT_FORM, {"answer": "Refund the shipping only"}, "answered", id="answered"),
    ],
)
def test_a_decision_tells_each_approver_the_request_closed_and_who_decided(
    system_client,
    acme,
    admin_acme,
    member_only,
    names,
    redis_client_mock,
    django_capture_on_commit_callbacks,
    form,
    body,
    expected_status,
):
    graph, start = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme),
        graph,
        approver_user_ids=[admin_acme.id, member_only.id],
        **form,
    )
    connect(graph, start.id, node["id"])
    session = waiting_session(system_client, graph, node)
    approver = org_client(member_only, acme)
    request_id = request_id_of(approver, session)
    redis_client_mock.publish.reset_mock()

    with django_capture_on_commit_callbacks(execute=True):
        response = answer(approver, request_id, body)

    assert response.status_code == 200, response.content
    expected = closed(request_id, expected_status, "Mia Member")
    assert approval_events(redis_client_mock) == {
        channel(acme, admin_acme): [expected],
        channel(acme, member_only): [expected],
    }


@pytest.mark.django_db
def test_a_decision_is_kept_and_the_session_resumes_when_telling_the_approvers_fails(
    system_client,
    acme,
    admin_acme,
    member_only,
    two_approvers,
    redis_client_mock,
    django_capture_on_commit_callbacks,
):
    graph, node = two_approvers
    session = waiting_session(system_client, graph, node)
    approver = org_client(member_only, acme)
    request_id = request_id_of(approver, session)
    redis_client_mock.publish.reset_mock()

    def publish(published_channel, message):
        if str(published_channel).startswith(CHANNEL_PREFIX):
            raise redis.exceptions.ConnectionError("Redis is down")
        return 2

    redis_client_mock.publish.side_effect = publish

    with django_capture_on_commit_callbacks(execute=True):
        response = answer(approver, request_id, {"decision": "approved"})

    assert response.status_code == 200, response.content
    assert ApprovalRequest.objects.get(pk=request_id).status == "approved"
    (resumed,) = published_session_payloads(redis_client_mock)
    assert resumed["id"] == session.id


@pytest.fixture
def stream_redis():
    client = fakeredis.FakeRedis(decode_responses=True)
    yield client
    client.close()


@pytest.fixture
def due_consumer(stream_redis):
    from tables.services.approvals.requests_due_consumer import ApprovalRequestsDueConsumer

    consumer = ApprovalRequestsDueConsumer(stream_redis, "host-a", sleep=lambda _seconds: None)
    consumer.start()
    return consumer


@pytest.mark.django_db
def test_a_timeout_tells_each_approver_the_request_timed_out(
    system_client,
    acme,
    admin_acme,
    member_only,
    names,
    redis_client_mock,
    stream_redis,
    due_consumer,
    django_capture_on_commit_callbacks,
):
    graph, start = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme),
        graph,
        approver_user_ids=[admin_acme.id, member_only.id],
        timeout_enabled=True,
        timeout_seconds=3600,
    )
    connect(graph, start.id, node["id"])
    session = waiting_session(system_client, graph, node)
    request_id = request_id_of(org_client(member_only, acme), session)
    ApprovalRequest.objects.filter(pk=request_id).update(
        expires_at=ApprovalRequest.objects.get(pk=request_id).created_at
    )
    redis_client_mock.publish.reset_mock()

    # Manager's sweep reports the overdue request on the stream Django consumes.
    stream_redis.xadd(DUE_STREAM, {"request_id": str(request_id), "reason": "expired"})
    with django_capture_on_commit_callbacks(execute=True):
        due_consumer.process_new(block_milliseconds=None)

    assert ApprovalRequest.objects.get(pk=request_id).status == "timed_out"
    expected = closed(request_id, "timed_out", None)
    assert approval_events(redis_client_mock) == {
        channel(acme, admin_acme): [expected],
        channel(acme, member_only): [expected],
    }


# --- Closed: a stop, or crew finishing the session -------------------------------------------


@pytest.mark.django_db
def test_stopping_a_waiting_session_tells_each_approver_the_request_was_cancelled(
    system_client,
    acme,
    admin_acme,
    member_only,
    two_approvers,
    redis_client_mock,
    django_capture_on_commit_callbacks,
):
    graph, node = two_approvers
    session = waiting_session(system_client, graph, node)
    request_id = request_id_of(org_client(member_only, acme), session)
    redis_client_mock.publish.reset_mock()

    with django_capture_on_commit_callbacks(execute=True):
        stopped = org_client(admin_acme, acme).post(f"/api/sessions/{session.id}/stop/")

    assert stopped.status_code == 204, stopped.content
    expected = closed(request_id, "cancelled", None)
    assert approval_events(redis_client_mock) == {
        channel(acme, admin_acme): [expected],
        channel(acme, member_only): [expected],
    }


@pytest.mark.django_db
def test_crew_finishing_a_session_with_an_open_request_tells_each_approver_it_was_cancelled(
    system_client,
    acme,
    admin_acme,
    member_only,
    two_approvers,
    redis_client_mock,
    monkeypatch,
    django_capture_on_commit_callbacks,
):
    graph, node = two_approvers
    session = waiting_session(system_client, graph, node)
    request_id = request_id_of(org_client(member_only, acme), session)
    redis_client_mock.publish.reset_mock()
    worker_redis = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(redis_pubsub.RedisPubSub, "_create_redis_client", lambda self: worker_redis)
    # close_old_connections() would drop the test's transactional connection.
    monkeypatch.setattr(redis_pubsub, "close_old_connections", lambda: None)
    worker = redis_pubsub.RedisPubSub()
    # The worker may publish through its own client: listen there too.
    listener = worker_redis.pubsub()
    listener.psubscribe(f"{CHANNEL_PREFIX}*")
    listener.get_message(timeout=1)

    with django_capture_on_commit_callbacks(execute=True):
        worker.session_status_handler(
            {
                "data": json.dumps(
                    {"session_id": session.id, "status": "error", "status_data": {}}
                )
            }
        )

    assert ApprovalRequest.objects.get(pk=request_id).status == "cancelled"
    events = approval_events(redis_client_mock)
    while (message := listener.get_message(timeout=0.1)) is not None:
        if message["type"] == "pmessage":
            events.setdefault(message["channel"], []).append(json.loads(message["data"]))
    expected = closed(request_id, "cancelled", None)
    assert events == {
        channel(acme, admin_acme): [expected],
        channel(acme, member_only): [expected],
    }


# --- The stream: GET /api/approval-requests/subscribe/<org_id>/ ------------------------------


@pytest.fixture
def member_of_both(member_only, beta, role_member):
    """Member of Acme (from `member_only`) and of Beta."""
    OrganizationUser.objects.create(user=member_only, org=beta, role=role_member)
    return member_only


@pytest.fixture
def outsider(django_user_model, beta, role_member):
    """A member of Beta only."""
    user = django_user_model.objects.create_user(
        email="beta-only-approvals@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=beta, role=role_member)
    return user


def _subscribe(user, org, api_key_org=None):
    ticket, _ = sse_ticket_service.issue(
        user, api_key_org_id=None if api_key_org is None else api_key_org.id
    )
    return Client().get(reverse("approval-requests-subscribe", args=[org.id]), {"ticket": ticket})


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("caller", "key_org", "expected_status"),
    [
        pytest.param("member_only", None, 200, id="member"),
        pytest.param("superadmin", None, 200, id="superadmin"),
        pytest.param("outsider", None, 404, id="not-a-member"),
        pytest.param("member_of_both", "acme", 200, id="user-key-of-the-org"),
        pytest.param("member_of_both", "beta", 404, id="user-key-of-another-org"),
    ],
)
def test_only_a_member_of_the_org_opens_its_approvals_stream(
    request, acme, caller, key_org, expected_status
):
    user = request.getfixturevalue(caller)
    api_key_org = None if key_org is None else request.getfixturevalue(key_org)

    response = _subscribe(user, acme, api_key_org)

    assert response.status_code == expected_status, getattr(response, "content", b"")[:500]
    assert response.streaming is (expected_status == 200)


@pytest.fixture
def fake_async_redis(monkeypatch):
    redis_client = fakeredis.FakeAsyncRedis(decode_responses=True)
    # Every stream reads Redis through this singleton.
    monkeypatch.setattr(sse_mixins.redis_service, "_async_redis_client", redis_client)
    yield redis_client


def _approvals_stream(user, org):
    """The stream the subscribe URL serves to `user`, as its view would open it."""
    url = reverse("approval-requests-subscribe", args=[org.id])
    match = resolve(url)
    view = match.func.view_class()
    view.setup(RequestFactory().get(url), *match.args, **match.kwargs)
    view.user = user
    view.api_key_org_id = None
    return view.event_stream()


async def _wait_until_subscribed(redis_client, subscribed_channel):
    async with asyncio.timeout(2):
        while dict(await redis_client.pubsub_numsub(subscribed_channel))[subscribed_channel] == 0:
            await asyncio.sleep(0.01)


async def _close_while_waiting(frames):
    # A client disconnect cancels the task iterating the stream; that is how it ends.
    pending_frame = asyncio.ensure_future(anext(frames))
    await asyncio.sleep(0.05)
    pending_frame.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending_frame


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_a_member_gets_ready_then_the_events_of_their_own_channel_only(
    fake_async_redis, acme, admin_acme, member_only
):
    frames = _approvals_stream(member_only, acme)

    ready = [
        await asyncio.wait_for(anext(frames), timeout=2),
        await asyncio.wait_for(anext(frames), timeout=2),
    ]
    await _wait_until_subscribed(fake_async_redis, channel(acme, member_only))
    # Another approver's event goes first: Redis keeps the order, so if it reached this
    # stream it would be what the stream yields next.
    await fake_async_redis.publish(
        channel(acme, admin_acme), json.dumps(closed(41, "approved", "Zoe Admin"))
    )
    own_event = closed(42, "rejected", "Zoe Admin")
    await fake_async_redis.publish(channel(acme, member_only), json.dumps(own_event))
    event_line = await asyncio.wait_for(anext(frames), timeout=2)
    data_frame = await asyncio.wait_for(anext(frames), timeout=2)
    await _close_while_waiting(frames)

    assert ready[0] == "event: ready\n"
    assert json.loads(ready[1].removeprefix("data: ")) == {}
    assert event_line == "event: approval\n"
    assert json.loads(data_frame.removeprefix("data: ")) == own_event

