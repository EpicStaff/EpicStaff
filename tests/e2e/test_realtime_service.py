"""The realtime service through nginx: who may open the voice WebSocket, and what a provider failure does.

No audio and no real provider. A voice session is `POST /api/init-realtime/` (a single-use
`connection_key`, published to the realtime service over Redis) and then a WebSocket to
`/realtime/?token=<access JWT>&connection_key=<key>` (src/realtime/api/main.py). The service

- closes before accepting, which a client sees as an HTTP 403 on the upgrade, for a missing or
  invalid token (an API key is not one), a missing or unknown key, and a user who is not a
  member of the agent's organization (a superadmin is admitted anywhere); a refused attempt
  does not use the key up;
- otherwise accepts, takes the key (single-use), builds the provider client from the agent's
  realtime config and connects to the provider. For OpenAI the address is the config's
  `base_url` + `/v1/realtime`, so a config pointing at mock-llm makes the service call mock-llm
  with the config's key, which mock-llm cannot answer as a WebSocket. The service sends the
  browser no error frame for that; it ends the session and reports it to Django, which stamps the
  chat `ended` with `end_reason=error`.

A real voice round trip needs a stand-in for OpenAI's realtime WebSocket protocol (session.created,
session.update, input_audio_buffer.append, response.audio.delta ...) behind mock-llm, so it is not
built here.
"""

import hashlib
import re
import uuid

import pytest

from helpers.accounts import create_account, create_role, jwt_client, login
from helpers.api import ApiClient, page_results
from helpers.bootstrap import Bootstrap
from helpers.mock_llm import MockLlmClient
from helpers.polling import poll
from helpers.realtime import (
    OPENAI,
    SocketOutcome,
    create_agent_definition,
    create_config,
    create_realtime_agent,
    create_secret,
    open_voice_socket,
    start_voice_session,
)
from helpers.redaction import Secret, register_secret

# The service appends /v1/realtime to the base URL, so this one is mock-llm's own root.
MOCK_LLM_ROOT_IN_STACK = "http://mock-llm:8080"
REALTIME_PATH_ON_MOCK_LLM = "/v1/realtime"
SESSION_END_TIMEOUT_SECONDS = 60
REFUSED_UPGRADE_STATUS = 403


@pytest.fixture(scope="module")
def provider_key() -> str:
    return register_secret(f"sk-e2e-voice-{uuid.uuid4()}")


@pytest.fixture(scope="module")
def voice_agent(user_client: ApiClient, superadmin_client: ApiClient, provider_key: str) -> dict:
    """A realtime agent on an OpenAI config whose key is a secret and whose address is mock-llm.

    The secret is created by the superadmin: the secrets API takes a user session, not an API key.
    """
    config = create_config(
        user_client,
        OPENAI,
        api_key_secret_id=create_secret(superadmin_client, provider_key),
        base_url=MOCK_LLM_ROOT_IN_STACK,
    )
    return create_realtime_agent(user_client, OPENAI, config["id"])


def new_key(user_client: ApiClient, voice_agent: dict) -> str:
    return start_voice_session(user_client, voice_agent["agent_definition"])


# Reachability


def test_realtime_route_is_proxied_by_nginx(anonymous_client: ApiClient) -> None:
    # A plain GET is no WebSocket upgrade: the realtime service (FastAPI) answers it 404 as JSON,
    # where nginx without the service would answer 502 and nginx's own 404 is HTML.
    response = anonymous_client.get("/realtime/", expect=None)
    assert response.status_code == 404, response.status_code
    assert response.headers["content-type"].startswith("application/json")


# Refusals


def test_socket_without_a_token_is_refused(user_client: ApiClient, voice_agent: dict) -> None:
    outcome = open_voice_socket({"connection_key": new_key(user_client, voice_agent)})
    assert outcome.handshake_status == REFUSED_UPGRADE_STATUS


def test_socket_with_an_invalid_token_is_refused(user_client: ApiClient, voice_agent: dict) -> None:
    outcome = open_voice_socket({"token": "not-a-jwt", "connection_key": new_key(user_client, voice_agent)})
    assert outcome.handshake_status == REFUSED_UPGRADE_STATUS


def test_an_api_key_is_not_a_voice_token(user_client: ApiClient, bootstrap: Bootstrap, voice_agent: dict) -> None:
    outcome = open_voice_socket(
        {"token": bootstrap.user_api_key, "connection_key": new_key(user_client, voice_agent)}
    )
    assert outcome.handshake_status == REFUSED_UPGRADE_STATUS


def test_socket_without_a_connection_key_is_refused(superadmin_access_token: Secret) -> None:
    assert open_voice_socket({"token": superadmin_access_token}).handshake_status == REFUSED_UPGRADE_STATUS


def test_socket_with_an_unknown_connection_key_is_refused(superadmin_access_token: Secret) -> None:
    outcome = open_voice_socket({"token": superadmin_access_token, "connection_key": str(uuid.uuid4())})
    assert outcome.handshake_status == REFUSED_UPGRADE_STATUS


def test_user_outside_the_agents_organization_is_refused_and_the_key_survives(
    user_client: ApiClient,
    superadmin_client: ApiClient,
    anonymous_client: ApiClient,
    viewer_access_token: Secret,
    voice_agent: dict,
) -> None:
    key = new_key(user_client, voice_agent)
    # A user with no organization at all; the login also gives the key time to reach the service.
    outsider = login(anonymous_client, create_account(superadmin_client, prefix="e2e-voice-outsider"))
    refused = open_voice_socket({"token": outsider.access, "connection_key": key})
    assert refused.handshake_status == REFUSED_UPGRADE_STATUS

    # The same key still opens for a member: the refusal did not use it up. A key the service
    # has not stored yet is refused the same way, so the member's attempt repeats until it is
    # accepted.
    admitted = poll(
        lambda: open_voice_socket({"token": viewer_access_token, "connection_key": key}, wait_seconds=5),
        lambda outcome: outcome.handshake_status != REFUSED_UPGRADE_STATUS,
        timeout=15,
        interval=0.5,
        describe="the member to be admitted with the key the outsider was refused with",
    )
    assert admitted.handshake_status == 101


# An admitted session whose provider cannot be reached


class FailedSession:
    """One admitted session on the mock provider: what the socket did and what the stack recorded."""

    def __init__(self, key: str, outcome: SocketOutcome, chat: dict, provider_calls: list[dict]) -> None:
        self.key = key
        self.outcome = outcome
        self.chat = chat
        self.provider_calls = provider_calls


@pytest.fixture(scope="module")
def failed_session(
    user_client: ApiClient,
    superadmin_client: ApiClient,
    viewer_access_token: Secret,
    mock_llm: MockLlmClient,
    voice_agent: dict,
) -> FailedSession:
    key = new_key(user_client, voice_agent)
    marker = mock_llm.marker()
    # Repeated while the key is not stored yet (refused as an unknown key); once the service has
    # taken it the attempt is accepted and runs to its end.
    outcome = poll(
        lambda: open_voice_socket({"token": viewer_access_token, "connection_key": key}),
        lambda attempt: attempt.handshake_status != REFUSED_UPGRADE_STATUS,
        timeout=30,
        interval=0.5,
        describe="the voice WebSocket to be accepted",
    )

    def find_chat() -> dict | None:
        chats = page_results(
            superadmin_client.get(
                "/api/realtime-agent-chats/",
                params={"rt_agent_definition": voice_agent["agent_definition"], "limit": 1000},
            ).json()
        )
        return next((chat for chat in chats if chat["connection_key"] == key), None)

    chat = poll(
        find_chat,
        lambda found: found is not None and found["ended_at"] is not None,
        timeout=SESSION_END_TIMEOUT_SECONDS,
        describe="the voice chat to be reported ended",
    )
    return FailedSession(key, outcome, chat, mock_llm.calls_since(marker, REALTIME_PATH_ON_MOCK_LLM))


def test_valid_ticket_upgrades_the_socket(failed_session: FailedSession) -> None:
    assert failed_session.outcome.handshake_status == 101


def test_session_ends_when_the_provider_cannot_be_connected(failed_session: FailedSession) -> None:
    # The service closes the browser's socket; it sends no error frame first.
    assert failed_session.outcome.ended, "the service kept the socket open after the provider failed"
    assert failed_session.outcome.text_messages == []


def test_chat_is_stamped_ended_with_an_error(failed_session: FailedSession) -> None:
    assert failed_session.chat["end_reason"] == "error"
    assert failed_session.chat["ended_at"] is not None


def test_service_called_the_configured_address_with_the_configs_key(
    failed_session: FailedSession, provider_key: str
) -> None:
    [call] = [call for call in failed_session.provider_calls if call["method"] == "GET"]
    assert call["path"] == REALTIME_PATH_ON_MOCK_LLM
    assert call["headers"].get("upgrade", "").lower() == "websocket"
    expected = hashlib.sha256(f"Bearer {provider_key}".encode()).hexdigest()[:12]
    assert call["authorization_fingerprint"] == expected


def test_connection_key_is_single_use(failed_session: FailedSession, viewer_access_token: Secret) -> None:
    outcome = open_voice_socket({"token": viewer_access_token, "connection_key": failed_session.key})
    assert outcome.handshake_status == REFUSED_UPGRADE_STATUS


# Starting a session


def test_session_cannot_start_for_an_agent_without_a_provider_config(user_client: ApiClient) -> None:
    agent = create_realtime_agent(user_client)
    response = user_client.post(
        "/api/init-realtime/", json={"agent_definition_id": agent["agent_definition"]}, expect=None
    )
    assert response.status_code == 400, response.text


def test_session_cannot_start_when_the_config_has_no_key(user_client: ApiClient) -> None:
    config = create_config(user_client, OPENAI, base_url=MOCK_LLM_ROOT_IN_STACK)
    agent = create_realtime_agent(user_client, OPENAI, config["id"])
    response = user_client.post(
        "/api/init-realtime/", json={"agent_definition_id": agent["agent_definition"]}, expect=None
    )
    assert response.status_code == 400, response.text


def test_session_cannot_start_for_an_agent_of_another_organization(
    user_client: ApiClient, other_org_superadmin_client: ApiClient
) -> None:
    foreign_agent = create_agent_definition(other_org_superadmin_client)
    foreign = user_client.post("/api/init-realtime/", json={"agent_definition_id": foreign_agent["id"]}, expect=None)
    unknown = user_client.post("/api/init-realtime/", json={"agent_definition_id": 2_000_000_000}, expect=None)
    assert foreign.status_code == unknown.status_code == 400
    # Another organization's agent is refused exactly like a missing one.
    assert re.sub(r"\d", "", foreign.text) == re.sub(r"\d", "", unknown.text)


def test_session_start_needs_a_login(anonymous_client: ApiClient, voice_agent: dict) -> None:
    response = anonymous_client.post(
        "/api/init-realtime/", json={"agent_definition_id": voice_agent["agent_definition"]}, expect=None
    )
    assert response.status_code == 401, response.text


def test_viewer_of_the_organization_may_start_a_session(
    viewer_client: ApiClient, voice_agent: dict
) -> None:
    # Starting a session is a read of the agent (`agents:read`), which a Viewer has.
    assert start_voice_session(viewer_client, voice_agent["agent_definition"])


def test_member_without_agents_read_cannot_start_a_session(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int, voice_agent: dict
) -> None:
    role_id = create_role(
        superadmin_client, org_id, "E2E No Agents", [{"resource_type": "llm_configs", "actions": ["read"]}]
    )
    account = create_account(superadmin_client, org_id=org_id, role_id=role_id, prefix="e2e-noagents")
    client = jwt_client(login(anonymous_client, account), org_id)
    try:
        response = client.post(
            "/api/init-realtime/", json={"agent_definition_id": voice_agent["agent_definition"]}, expect=None
        )
        assert response.status_code == 403, response.text
    finally:
        client.close()
