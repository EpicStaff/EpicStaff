"""An open SSE stream keeps checking that its user may still read what it streams.

`authorize()` decides who may open a stream, but a user can lose access while it is open:
removed from the organisation, deactivated, or left without the permission. Once
`access_recheck_interval` seconds have passed since the last successful check, the stream
runs the view's check again before it sends the next frame; when the check refuses, the
stream ends without sending that frame or any later one. A stream whose user keeps access
goes on unchanged, and the re-check holds no database connection while the stream waits.
"""

import asyncio
import itertools
import json
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import fakeredis
import pytest
from asgiref.sync import ThreadSensitiveContext, sync_to_async
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import RequestFactory
from rest_framework.exceptions import PermissionDenied

from ai_models.models import LLMConfig, LLMModel, Provider
from rbac.identity.tickets import sse_ticket_service
from rbac.models import OrganizationUser
from tables.models import Graph, Session
from tables.models.flow_assistant_models import (
    FlowAssistant,
    FlowAssistantConversation,
    FlowAssistantMessage,
)
from tables.services.llm_clients.base import DoneEvent, TokenEvent, ToolCallEvent
from tables.services.redis_service import RedisService
from tables.utils.mixins import SSEMixin
from tables.views import sse_views
from tables.views.flow_assistant_views import FlowAssistantStreamView
from tables.views.sse_views import RunSessionSSEView
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

RECHECK_SECONDS = 0.3
# Longer than any pause a test stream makes between two frames.
IDLE_SECONDS = 1.5
# A stream that ignores lost access would send forever; stop reading after this many frames.
MAX_FRAMES = 12


@pytest.fixture(autouse=True)
def short_access_recheck_interval(monkeypatch):
    monkeypatch.setattr(SSEMixin, "access_recheck_interval", RECHECK_SECONDS)


@pytest.fixture(autouse=True)
def fake_ticket_redis():
    with patch(
        "rbac.identity.tickets.get_redis_connection", return_value=fakeredis.FakeStrictRedis()
    ):
        yield


@pytest.fixture
def fake_async_redis(monkeypatch):
    redis_client = fakeredis.FakeAsyncRedis(decode_responses=True)
    # The SSE mixin and the view share this singleton.
    monkeypatch.setattr(sse_views.redis_service, "_async_redis_client", redis_client)
    return redis_client


class _StreamReader:
    """Reads an open stream the way a client does, without cancelling a pending read."""

    def __init__(self, response):
        self._frames = aiter(response.streaming_content)
        self._pending = None
        self.ended = False

    async def read(self) -> list[str]:
        """The frames sent until the stream ends or stays silent for IDLE_SECONDS."""
        received = []
        while not self.ended and len(received) < MAX_FRAMES:
            if self._pending is None:
                self._pending = asyncio.ensure_future(anext(self._frames))
            done, _ = await asyncio.wait({self._pending}, timeout=IDLE_SECONDS)
            if not done:
                break
            frame, self._pending = self._pending, None
            try:
                received.append(frame.result().decode())
            except StopAsyncIteration:
                self.ended = True
        return received

    async def close(self):
        if self._pending is not None:
            self._pending.cancel()
            await asyncio.gather(self._pending, return_exceptions=True)


async def _open_stream(view_class, user, **url_kwargs) -> _StreamReader:
    ticket, _ = await sync_to_async(sse_ticket_service.issue)(user)
    request = RequestFactory().get("/stream/", {"ticket": ticket})
    response = await view_class.as_view()(request, **url_kwargs)
    assert response.status_code == 200, response.content
    return _StreamReader(response)


async def _database_connection_is_open() -> bool:
    # Read where the stream's queries run: Django keeps one connection per thread.
    return await sync_to_async(lambda: connection.connection is not None)()


def _remove_membership(user):
    OrganizationUser.objects.filter(user=user).delete()


def _deactivate(user):
    get_user_model().objects.filter(pk=user.pk).update(is_active=False)


LOSE_ACCESS = pytest.mark.parametrize(
    "lose_access", [_remove_membership, _deactivate], ids=["membership-removed", "deactivated"]
)


# ── SSEMixin ────────────────────────────────────────────────────────────────


class _StreamAdmittingOnlyTheFirstCheck(SSEMixin):
    """Its user may open it, then loses access: every later check refuses."""

    checks = 0

    async def authorize(self, request, *args, **kwargs):
        self.checks += 1
        return None if self.checks == 1 else self.refuse(PermissionDenied())

    async def get_initial_data(self):
        return
        yield

    async def get_live_updates(self, pubsub):
        for number in itertools.count(1):
            yield {"event": "live", "data": number}
            await asyncio.sleep(RECHECK_SECONDS * 2)


class _StreamWhoseReadFailsWhenInterrupted(_StreamAdmittingOnlyTheFirstCheck):
    """Refuses its user after the first check; its pending read fails when it is cut short,
    as a Redis read does when its connection breaks while the stream is being closed."""

    async def get_live_updates(self, pubsub):
        yield {"event": "live", "data": 1}
        try:
            await asyncio.sleep(IDLE_SECONDS * 10)
        except asyncio.CancelledError:
            raise ConnectionError("Redis connection lost") from None
        yield {"event": "live", "data": 2}


class _StreamAlwaysAdmitting(SSEMixin):
    """Its check queries the database, like every real one; each frame reports the connection."""

    async def authorize(self, request, *args, **kwargs):
        await Session.objects.acount()
        return None

    async def get_initial_data(self):
        return
        yield

    async def get_live_updates(self, pubsub):
        for _ in range(4):
            await asyncio.sleep(RECHECK_SECONDS * 1.5)
            yield {"event": "live", "data": await _database_connection_is_open()}


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_stream_ends_without_sending_frames_produced_after_access_is_refused(
    fake_async_redis, member_only
):
    async with ThreadSensitiveContext():
        stream = await _open_stream(_StreamAdmittingOnlyTheFirstCheck, member_only)
        frames = await stream.read()
        await stream.close()

    assert (frames, stream.ended) == (["event: live\n", "data: 1\n\n"], True)


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_refused_stream_whose_pending_read_fails_ends_without_an_error_frame(
    fake_async_redis, member_only
):
    # The refused user may learn nothing more from the stream, not even that it failed.
    async with ThreadSensitiveContext():
        stream = await _open_stream(_StreamWhoseReadFailsWhenInterrupted, member_only)
        frames = await stream.read()
        await stream.close()

    assert (frames, stream.ended) == (["event: live\n", "data: 1\n\n"], True)


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_stream_of_a_user_who_keeps_access_goes_on_past_rechecks_without_a_connection(
    fake_async_redis, member_only
):
    async with ThreadSensitiveContext():
        stream = await _open_stream(_StreamAlwaysAdmitting, member_only)
        frames = await stream.read()
        await stream.close()

    # Each frame is produced after the check before the previous one: `false` means that
    # check did not leave the connection open while the stream waited.
    assert (frames, stream.ended) == (["event: live\n", "data: false\n\n"] * 4, True)


# ── GET /api/run-session/subscribe/<id>/ ─────────────────────────────────────


def _running_session(org) -> int:
    graph = Graph.objects.create(name="sse-recheck-flow", org=org)
    return Session.objects.create(graph=graph, status=Session.SessionStatus.RUN, variables={}).id


async def _publish_status(redis_client, session_id, status):
    await redis_client.publish(
        f"session:update:{session_id}:status",
        json.dumps({"session_id": session_id, "status": status, "status_data": {}}),
    )


async def _publish_graph_message(redis_client, session_id, uuid):
    await redis_client.publish(
        f"session:update:{session_id}:messages",
        json.dumps({"session_id": session_id, "uuid": uuid}),
    )


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@LOSE_ACCESS
async def test_run_session_stream_sends_nothing_published_after_access_is_lost(
    fake_async_redis, member_only, acme, lose_access
):
    session_id = await sync_to_async(_running_session)(acme)

    async with ThreadSensitiveContext():
        stream = await _open_stream(RunSessionSSEView, member_only, session_id=session_id)
        initial_frames = await stream.read()
        await _publish_status(fake_async_redis, session_id, "run")
        frames_with_access = await stream.read()

        await sync_to_async(lose_access)(member_only)
        await asyncio.sleep(RECHECK_SECONDS * 2)
        await _publish_graph_message(fake_async_redis, session_id, "uuid-after-access-lost")
        await _publish_status(fake_async_redis, session_id, "run")
        frames_without_access = await stream.read()
        await stream.close()

    assert initial_frames[0] == "event: status\n"
    assert frames_with_access[0] == "event: status\n"
    assert (frames_without_access, stream.ended) == ([], True)


# ── GET /api/flow-assistants/<graph_id>/conversations/<id>/stream/ ───────────


def _conversation_awaiting_a_reply(user, org) -> tuple[int, int]:
    provider = Provider.objects.create(name="openai")
    llm_config = LLMConfig.objects.create(
        custom_name="sse-recheck-gpt",
        model=LLMModel.objects.create(name="gpt-4o", llm_provider=provider),
        org=org,
    )
    graph = Graph.objects.create(name="sse-recheck-assistant-flow", org=org)
    conversation = FlowAssistantConversation.objects.create(
        flow_assistant=FlowAssistant.objects.create(graph=graph, llm_config=llm_config),
        user=user,
    )
    FlowAssistantMessage.objects.bulk_create(
        [
            FlowAssistantMessage(conversation=conversation, message_index=0, role="system", content="sys"),
            FlowAssistantMessage(conversation=conversation, message_index=1, role="user", content="go"),
        ]
    )
    return graph.id, conversation.id


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_assistant_stream_ends_when_access_is_lost_during_the_reply(
    fake_async_redis, member_only, acme
):
    graph_id, conversation_id = await sync_to_async(_conversation_awaiting_a_reply)(
        member_only, acme
    )
    resume_reply = asyncio.Event()
    llm_calls = 0

    async def fake_llm_stream(messages, tools):
        # First turn: a tool call, sent at once. Second turn: waits until the test lets it go on.
        nonlocal llm_calls
        llm_calls += 1
        if llm_calls == 1:
            yield ToolCallEvent(id="call_1", name="get_flow_overview", args={})
        else:
            await resume_reply.wait()
            yield TokenEvent(content="Written after access was lost.")
        yield DoneEvent()

    llm_client = MagicMock()
    llm_client.stream_completion = fake_llm_stream
    with (
        patch(
            "tables.services.flow_assistant.service.get_llm_client", return_value=llm_client
        ),
        patch(
            "tables.services.flow_assistant.helpers.RedisService",
            return_value=MagicMock(redis_client=fakeredis.FakeRedis()),
        ),
    ):
        async with ThreadSensitiveContext():
            stream = await _open_stream(
                FlowAssistantStreamView,
                member_only,
                graph_id=graph_id,
                conversation_id=conversation_id,
            )
            frames_with_access = await stream.read()

            await sync_to_async(_remove_membership)(member_only)
            await asyncio.sleep(RECHECK_SECONDS * 2)
            resume_reply.set()
            frames_without_access = await stream.read()
            await stream.close()

    assert "event: tool_call\n" in frames_with_access
    assert (frames_without_access, stream.ended) == ([], True)


@pytest.fixture
def spend_ledger_redis():
    """The Redis client the spend-limit admission check reads the organisation's limits from."""
    redis_client = fakeredis.FakeRedis()
    with patch.object(RedisService(), "_redis_client", redis_client):
        yield redis_client


def _reach_the_yearly_spend_limit(redis_client, org_id):
    year = datetime.now(UTC).year
    redis_client.hset(f"org:{org_id}:spend:limits", mapping={"year": "100.00"})
    redis_client.set(f"org:{org_id}:spend:year:{year}", "150")


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_assistant_reply_in_progress_is_not_cut_when_the_spend_limit_is_reached(
    fake_async_redis, spend_ledger_redis, member_only, acme
):
    # Admission (spend limit, active organisation, plugin) is decided when the reply
    # starts; the user keeps access, so the re-checks during the reply must let it finish.
    graph_id, conversation_id = await sync_to_async(_conversation_awaiting_a_reply)(
        member_only, acme
    )
    resume_reply = asyncio.Event()
    llm_calls = 0

    async def fake_llm_stream(messages, tools):
        nonlocal llm_calls
        llm_calls += 1
        if llm_calls == 1:
            yield ToolCallEvent(id="call_1", name="get_flow_overview", args={})
        else:
            await resume_reply.wait()
            yield TokenEvent(content="Written after the spend limit was reached.")
        yield DoneEvent()

    llm_client = MagicMock()
    llm_client.stream_completion = fake_llm_stream
    with (
        patch(
            "tables.services.flow_assistant.service.get_llm_client", return_value=llm_client
        ),
        patch(
            "tables.services.flow_assistant.helpers.RedisService",
            return_value=MagicMock(redis_client=fakeredis.FakeRedis()),
        ),
    ):
        async with ThreadSensitiveContext():
            stream = await _open_stream(
                FlowAssistantStreamView,
                member_only,
                graph_id=graph_id,
                conversation_id=conversation_id,
            )
            frames_before_the_limit = await stream.read()

            await sync_to_async(_reach_the_yearly_spend_limit)(spend_ledger_redis, acme.id)
            await asyncio.sleep(RECHECK_SECONDS * 2)
            resume_reply.set()
            frames_after_the_limit = await stream.read()
            await stream.close()

    assert "event: tool_call\n" in frames_before_the_limit
    assert any("Written after the spend limit was reached." in f for f in frames_after_the_limit)
    assert frames_after_the_limit[-2] == "event: done\n"
    assert stream.ended is True
