"""POST /realtime-agent-chats/end/ — the realtime service's callback that ends a chat.

Only the system API key may call it: the chat is found by connection_key alone, with no
org filter, so any other caller could end another org's chat by knowing its key.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from agents.models import AgentDefinition
from realtime.models import (
    OpenAIRealtimeConfig,
    RealtimeAgentChat,
    RealtimeAgentDefinition,
)
from tests.error_envelope import details_by_attr, error_codes
from tests.fixtures import *

OMITTED = object()


def _make_chat(org, connection_key):
    config = OpenAIRealtimeConfig.objects.create(custom_name="test-openai", org=org)
    agent_definition = AgentDefinition.objects.create(org=org, name="voice-agent")
    rt_agent_definition = RealtimeAgentDefinition.objects.create(
        agent_definition=agent_definition, openai_config=config
    )
    return RealtimeAgentChat.objects.create(
        rt_agent_definition=rt_agent_definition, connection_key=connection_key
    )


@pytest.fixture
def revoked_chat_ids(monkeypatch):
    """Records the chats whose session credentials the endpoint revokes."""
    from storage_credentials.services.session_credential_service import session_credential_service

    revoked = []
    monkeypatch.setattr(
        session_credential_service,
        "revoke_for_realtime_chat",
        revoked.append,
    )
    return revoked


@pytest.fixture
def system_client(api_client, env_api_key):
    api_client.credentials(HTTP_X_API_KEY=env_api_key[0])
    return api_client


def _end(client, **data):
    return client.post(
        reverse("realtimeagentchat-end"),
        data={key: value for key, value in data.items() if value is not OMITTED},
        format="json",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "duration, end_reason",
    # A connection nobody attached to is reported as timeout after 0 seconds.
    [(12.5, "completed"), (0, "timeout")],
    ids=["completed", "never-started"],
)
def test_system_key_ends_the_chat_and_revokes_its_credentials(
    default_org, system_client, revoked_chat_ids, duration, end_reason
):
    chat = _make_chat(default_org, "conn-under-test")

    response = _end(
        system_client,
        connection_key=chat.connection_key,
        duration_seconds=duration,
        end_reason=end_reason,
    )

    assert response.status_code == status.HTTP_200_OK, response.json()
    chat.refresh_from_db()
    assert chat.ended_at is not None
    assert (chat.duration_seconds, chat.end_reason) == (duration, end_reason)
    assert revoked_chat_ids == [chat.id]


@pytest.mark.django_db
def test_second_end_keeps_the_first_duration_and_reason(
    default_org, system_client, revoked_chat_ids
):
    chat = _make_chat(default_org, "conn-ended-twice")

    first = _end(system_client, connection_key=chat.connection_key, duration_seconds=12.5, end_reason="error")
    chat.refresh_from_db()
    first_ended_at = chat.ended_at
    second = _end(system_client, connection_key=chat.connection_key, duration_seconds=99.0, end_reason="completed")

    assert (first.status_code, second.status_code) == (status.HTTP_200_OK, status.HTTP_200_OK)
    chat.refresh_from_db()
    assert (chat.ended_at, chat.duration_seconds, chat.end_reason) == (first_ended_at, 12.5, "error")
    assert revoked_chat_ids == [chat.id, chat.id]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "end_reason, stored",
    [(OMITTED, "completed"), ("max_duration_exceeded", "error"), (5, "error")],
    ids=["missing", "unknown", "not-a-string"],
)
def test_end_reason_outside_the_known_values_is_stored_as_error(
    default_org, system_client, revoked_chat_ids, end_reason, stored
):
    chat = _make_chat(default_org, "conn-bad-reason")

    response = _end(system_client, connection_key=chat.connection_key, end_reason=end_reason)

    assert response.status_code == status.HTTP_200_OK
    chat.refresh_from_db()
    assert chat.end_reason == stored
    assert revoked_chat_ids == [chat.id]


@pytest.mark.django_db
@pytest.mark.parametrize("duration", ["abc", None], ids=["text", "null"])
def test_non_numeric_duration_is_stored_as_null_and_still_revokes(
    default_org, system_client, revoked_chat_ids, duration
):
    chat = _make_chat(default_org, "conn-bad-duration")

    response = _end(system_client, connection_key=chat.connection_key, duration_seconds=duration)

    assert response.status_code == status.HTTP_200_OK
    chat.refresh_from_db()
    assert chat.duration_seconds is None
    assert chat.ended_at is not None
    assert revoked_chat_ids == [chat.id]


@pytest.mark.django_db
def test_update_failure_does_not_skip_the_revoke(
    default_org, system_client, revoked_chat_ids, monkeypatch
):
    from django.db.models.query import QuerySet

    chat = _make_chat(default_org, "conn-update-fails")

    def failing_update(self, **kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(QuerySet, "update", failing_update)

    response = _end(system_client, connection_key=chat.connection_key)

    assert response.status_code == status.HTTP_200_OK
    assert revoked_chat_ids == [chat.id]


@pytest.mark.django_db
@pytest.mark.parametrize("caller", ["jwt_session", "user_api_key"])
def test_only_the_system_key_may_end_a_chat(
    request, default_org, api_client, caller
):
    """A same-org JWT session and a self-issued user API key are both refused."""
    chat = _make_chat(default_org, "conn-refused")
    if caller == "jwt_session":
        client = request.getfixturevalue("auth_client")
    else:
        client = api_client
        client.credentials(HTTP_X_API_KEY=request.getfixturevalue("user_api_key")[0])

    response = _end(client, connection_key=chat.connection_key)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.json()
    chat.refresh_from_db()
    assert chat.ended_at is None
