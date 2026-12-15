"""Voice channels and their Twilio settings through the API, and the inbound call webhook's refusals.

A channel (`/api/realtime-channels/`, resource `voice`) names a destination agent and gets an
unguessable `token`; its Twilio settings (`/api/twilio-channels/`, keyed by the channel's id) are
the account SID, an auth-token Secret and an optional phone number
(tables/views/model_view_sets.py, tables/serializers/model_serializers/realtime_serializers.py).

Nothing here reaches Twilio and no call is placed. A phone number is the one field that needs
Twilio: a new number is checked against the account (E.164 first, then the SID's shape, then a
call to Twilio), so only the two refusals that come before the call are tested. Placing or
answering a call stays manual: Twilio must reach the stack on a public HTTPS tunnel (the webhook
trigger the channel links to), sign its requests with the real auth token, and open the Media
Stream WebSocket, none of which exists in this stack.

The inbound webhook is `POST /voice/<channel token>` on the realtime service, also served through
nginx. Without a Twilio signature it can only refuse; the refusals that come from the channel's
own configuration are checked here.
"""

import uuid

import pytest

from helpers.api import ApiClient, assert_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.realtime import (
    OPENAI,
    assert_field_refused,
    create_config,
    create_realtime_agent,
    create_secret,
)
from helpers.redaction import register_secret

CHANNELS = "/api/realtime-channels/"
TWILIO_CHANNELS = "/api/twilio-channels/"
ACCOUNT_SID = "AC" + "0" * 32
OTHER_ACCOUNT_SID = "AC" + "1" * 32
# A valid E.164 number: the claim stops at the SID check below before anything is sent to Twilio.
PHONE_NUMBER = "+15551234567"


def channel_body(**fields: object) -> dict:
    return {"name": f"e2e-channel-{unique_suffix()}", "channel_type": "twilio", **fields}


def twilio_body(channel_id: int, token_secret_id: int, **fields: object) -> dict:
    return {"channel": channel_id, "account_sid": ACCOUNT_SID, "auth_token_secret_id": token_secret_id, **fields}


@pytest.fixture(scope="module")
def token_secret_id(superadmin_client: ApiClient) -> int:
    return create_secret(superadmin_client, register_secret(f"twilio-{uuid.uuid4()}"))


@pytest.fixture(scope="module")
def other_org_token_secret_id(other_org_superadmin_client: ApiClient) -> int:
    return create_secret(other_org_superadmin_client, register_secret(f"twilio-{uuid.uuid4()}"))


@pytest.fixture()
def channel(superadmin_client: ApiClient) -> dict:
    return superadmin_client.post(CHANNELS, json=channel_body(), expect=201).json()


# Channels


def test_channel_is_created_with_a_token(superadmin_client: ApiClient, org_id: int) -> None:
    body = channel_body()
    created = superadmin_client.post(CHANNELS, json=body, expect=201).json()
    assert created["name"] == body["name"]
    assert created["channel_type"] == "twilio"
    assert created["org"] == org_id
    assert str(uuid.UUID(created["token"])) == created["token"]
    assert created["is_enabled"] is True
    assert created["realtime_agent_definition"] is None
    assert created["twilio"] is None
    other = superadmin_client.post(CHANNELS, json=channel_body(), expect=201).json()
    assert other["token"] != created["token"]


def test_channel_is_pointed_at_an_agent_and_disabled(
    user_client: ApiClient, superadmin_client: ApiClient, channel: dict
) -> None:
    config = create_config(user_client, OPENAI)
    agent = create_realtime_agent(user_client, OPENAI, config["id"])
    updated = superadmin_client.patch(
        f"{CHANNELS}{channel['id']}/",
        json={"realtime_agent_definition": agent["agent_definition"], "is_enabled": False},
    ).json()
    assert updated["realtime_agent_definition"] == agent["agent_definition"]
    assert updated["is_enabled"] is False
    assert updated["token"] == channel["token"]

    disabled = page_results(superadmin_client.get(CHANNELS, params={"is_enabled": "false", "limit": 1000}).json())
    assert channel["id"] in {listed["id"] for listed in disabled}
    for_agent = page_results(
        superadmin_client.get(CHANNELS, params={"realtime_agent_definition": agent["agent_definition"]}).json()
    )
    assert [listed["id"] for listed in for_agent] == [channel["id"]]


def test_channel_cannot_point_at_another_organizations_agent(
    superadmin_client: ApiClient, other_org_superadmin_client: ApiClient
) -> None:
    foreign_agent = create_realtime_agent(other_org_superadmin_client)
    response = superadmin_client.post(
        CHANNELS, json=channel_body(realtime_agent_definition=foreign_agent["agent_definition"]), expect=None
    )
    assert_field_refused(response, "realtime_agent_definition", "does_not_exist")


@pytest.mark.parametrize(
    ("body", "code"),
    [({"name": ""}, "blank"), ({"name": "n" * 251}, "max_length"), ({"channel_type": "carrier-pigeon"}, "invalid_choice")],
    ids=["blank", "too-long", "type"],
)
def test_channel_fields_are_validated(superadmin_client: ApiClient, body: dict, code: str) -> None:
    refused = superadmin_client.post(CHANNELS, json={**channel_body(), **body}, expect=None)
    assert_field_refused(refused, next(iter(body)), code)


def test_deleted_channel_is_gone(superadmin_client: ApiClient, channel: dict) -> None:
    # A delete moves the channel to the recycle bin: it is out of the API like any deleted row.
    superadmin_client.delete(f"{CHANNELS}{channel['id']}/", expect=204)
    assert_error(superadmin_client.get(f"{CHANNELS}{channel['id']}/", expect=None), 404, "not_found")
    listed = page_results(superadmin_client.get(CHANNELS, params={"limit": 1000}).json())
    assert channel["id"] not in {item["id"] for item in listed}


def test_role_without_voice_permission_is_refused(user_client: ApiClient, channel: dict) -> None:
    # The test role has no `voice` permission at all, not even to read.
    assert_error(user_client.get(CHANNELS, expect=None), 403, "permission_denied")
    assert_error(user_client.get(f"{CHANNELS}{channel['id']}/", expect=None), 403, "permission_denied")
    assert_error(user_client.post(CHANNELS, json=channel_body(), expect=None), 403, "permission_denied")
    assert_error(user_client.get(TWILIO_CHANNELS, expect=None), 403, "permission_denied")


def test_other_organization_does_not_see_the_channel(
    other_org_superadmin_client: ApiClient, channel: dict
) -> None:
    path = f"{CHANNELS}{channel['id']}/"
    assert_error(other_org_superadmin_client.get(path, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.patch(path, json={"name": "taken-over"}, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.delete(path, expect=None), 404, "not_found")
    listed = page_results(other_org_superadmin_client.get(CHANNELS, params={"limit": 1000}).json())
    assert channel["id"] not in {item["id"] for item in listed}


# Twilio settings


def test_twilio_settings_are_created_read_and_updated(
    superadmin_client: ApiClient, channel: dict, token_secret_id: int
) -> None:
    body = twilio_body(channel["id"], token_secret_id)
    created = superadmin_client.post(TWILIO_CHANNELS, json=body, expect=201).json()
    assert created["channel"] == channel["id"]
    assert created["account_sid"] == ACCOUNT_SID
    assert created["auth_token_secret_id"] == token_secret_id
    assert created["phone_number"] is None

    path = f"{TWILIO_CHANNELS}{channel['id']}/"
    assert superadmin_client.get(path).json()["account_sid"] == ACCOUNT_SID
    updated = superadmin_client.patch(path, json={"account_sid": OTHER_ACCOUNT_SID}).json()
    assert updated["account_sid"] == OTHER_ACCOUNT_SID
    # The channel shows its Twilio settings nested.
    nested = superadmin_client.get(f"{CHANNELS}{channel['id']}/").json()["twilio"]
    assert nested["account_sid"] == OTHER_ACCOUNT_SID
    assert nested["auth_token_secret_id"] == token_secret_id


def test_posting_twilio_settings_again_overwrites_them(
    superadmin_client: ApiClient, channel: dict, token_secret_id: int
) -> None:
    superadmin_client.post(TWILIO_CHANNELS, json=twilio_body(channel["id"], token_secret_id), expect=201)
    # One row per channel: a second POST is an update answered 200.
    again = superadmin_client.post(
        TWILIO_CHANNELS, json=twilio_body(channel["id"], token_secret_id, account_sid=OTHER_ACCOUNT_SID), expect=200
    ).json()
    assert again["account_sid"] == OTHER_ACCOUNT_SID
    listed = page_results(superadmin_client.get(TWILIO_CHANNELS, params={"limit": 1000}).json())
    assert [item["channel"] for item in listed].count(channel["id"]) == 1


def test_twilio_settings_are_deleted(superadmin_client: ApiClient, channel: dict, token_secret_id: int) -> None:
    superadmin_client.post(TWILIO_CHANNELS, json=twilio_body(channel["id"], token_secret_id), expect=201)
    path = f"{TWILIO_CHANNELS}{channel['id']}/"
    superadmin_client.delete(path, expect=204)
    assert_error(superadmin_client.get(path, expect=None), 404, "not_found")


@pytest.mark.parametrize("missing", ["channel", "account_sid", "auth_token_secret_id"])
def test_twilio_settings_need_channel_account_and_token(
    superadmin_client: ApiClient, channel: dict, token_secret_id: int, missing: str
) -> None:
    body = twilio_body(channel["id"], token_secret_id)
    del body[missing]
    assert_field_refused(superadmin_client.post(TWILIO_CHANNELS, json=body, expect=None), missing, "required")


def test_twilio_token_must_be_a_secret_of_the_organization(
    superadmin_client: ApiClient, channel: dict, other_org_token_secret_id: int
) -> None:
    for secret_id in (other_org_token_secret_id, 2_000_000_000):
        response = superadmin_client.post(TWILIO_CHANNELS, json=twilio_body(channel["id"], secret_id), expect=None)
        assert_field_refused(response, "auth_token_secret_id", "does_not_exist")


def test_phone_number_must_be_e164(superadmin_client: ApiClient, channel: dict, token_secret_id: int) -> None:
    response = superadmin_client.post(
        TWILIO_CHANNELS, json=twilio_body(channel["id"], token_secret_id, phone_number="555-1234"), expect=None
    )
    assert_field_refused(response, "phone_number", "invalid")
    assert_error(superadmin_client.get(f"{TWILIO_CHANNELS}{channel['id']}/", expect=None), 404, "not_found")


def test_phone_number_is_refused_for_a_malformed_account_sid_before_twilio_is_asked(
    superadmin_client: ApiClient, channel: dict, token_secret_id: int
) -> None:
    body = twilio_body(channel["id"], token_secret_id, phone_number=PHONE_NUMBER, account_sid="not-a-twilio-sid")
    assert_field_refused(superadmin_client.post(TWILIO_CHANNELS, json=body, expect=None), "account_sid", "invalid")
    assert_error(superadmin_client.get(f"{TWILIO_CHANNELS}{channel['id']}/", expect=None), 404, "not_found")


def test_twilio_phone_number_listing_needs_its_query(superadmin_client: ApiClient) -> None:
    # `sid` and `auth_token_secret_id` are both required; a malformed SID is refused before Twilio is asked.
    assert superadmin_client.get(f"{TWILIO_CHANNELS}phone-numbers/", expect=None).status_code == 400
    malformed = superadmin_client.get(
        f"{TWILIO_CHANNELS}phone-numbers/", params={"sid": "bad", "auth_token_secret_id": 1}, expect=None
    )
    assert malformed.status_code == 400


def test_other_organization_does_not_see_the_twilio_settings(
    superadmin_client: ApiClient,
    other_org_superadmin_client: ApiClient,
    channel: dict,
    token_secret_id: int,
    other_org_token_secret_id: int,
) -> None:
    superadmin_client.post(TWILIO_CHANNELS, json=twilio_body(channel["id"], token_secret_id), expect=201)
    path = f"{TWILIO_CHANNELS}{channel['id']}/"
    assert_error(other_org_superadmin_client.get(path, expect=None), 404, "not_found")
    edit = other_org_superadmin_client.patch(path, json={"account_sid": OTHER_ACCOUNT_SID}, expect=None)
    assert_error(edit, 404, "not_found")
    assert_error(other_org_superadmin_client.delete(path, expect=None), 404, "not_found")
    # Posting under the channel of another organization is refused like a missing channel, and
    # does not overwrite the settings.
    takeover_body = twilio_body(channel["id"], other_org_token_secret_id, account_sid=OTHER_ACCOUNT_SID)
    takeover = other_org_superadmin_client.post(TWILIO_CHANNELS, json=takeover_body, expect=None)
    assert_error(takeover, 404, "not_found")
    stored = superadmin_client.get(path).json()
    assert stored["account_sid"] == ACCOUNT_SID
    assert stored["auth_token_secret_id"] == token_secret_id


# Inbound call webhook through nginx


def test_call_to_an_unknown_channel_token_is_answered_404(anonymous_client: ApiClient) -> None:
    response = anonymous_client.post(f"/voice/{uuid.uuid4()}", expect=None)
    assert response.status_code == 404, response.text


def test_call_to_a_channel_without_an_agent_is_answered_404(anonymous_client: ApiClient, channel: dict) -> None:
    response = anonymous_client.post(f"/voice/{channel['token']}", expect=None)
    assert response.status_code == 404, response.text
    assert "no agent assigned" in response.json()["detail"]


def test_unsigned_call_to_a_channel_is_refused(
    user_client: ApiClient, superadmin_client: ApiClient, anonymous_client: ApiClient, token_secret_id: int
) -> None:
    # An agent and a signing token: the service checks Twilio's signature against the channel's
    # voice address (built from WEBHOOK_PUBLIC_BASE_URL), so a call without one is refused.
    agent = create_realtime_agent(user_client)
    channel = superadmin_client.post(
        CHANNELS, json=channel_body(realtime_agent_definition=agent["agent_definition"]), expect=201
    ).json()
    superadmin_client.post(TWILIO_CHANNELS, json=twilio_body(channel["id"], token_secret_id), expect=201)
    response = anonymous_client.post(f"/voice/{channel['token']}", expect=None)
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Invalid Twilio signature"


def test_call_to_a_disabled_channel_is_answered_404(
    user_client: ApiClient, superadmin_client: ApiClient, anonymous_client: ApiClient, token_secret_id: int
) -> None:
    agent = create_realtime_agent(user_client)
    channel = superadmin_client.post(
        CHANNELS, json=channel_body(realtime_agent_definition=agent["agent_definition"], is_enabled=False), expect=201
    ).json()
    superadmin_client.post(TWILIO_CHANNELS, json=twilio_body(channel["id"], token_secret_id), expect=201)
    # Django's lookup does not return a disabled channel, so the service sees none.
    response = anonymous_client.post(f"/voice/{channel['token']}", expect=None)
    assert response.status_code == 404, response.text
