"""Realtime (voice) provider configs: CRUD, validation, secret binding, organizations, deletion.

Three providers have a config API, each its own endpoint and table (tables/views/model_view_sets.py):
`/api/openai-realtime-configs/`, `/api/elevenlabs-realtime-configs/` and
`/api/gemini-realtime-configs/`. They share the rules, so most tests run once per provider:

- they are `llm_configs` resources (read / create / update / delete), organization-scoped, and a
  name is unique per organization and provider (checked by the serializer; there is no database
  constraint, so another organization may reuse a name);
- a field the serializer refuses is a 400 `invalid` naming the field;
- binding a config to a secret (the API key, for OpenAI also the transcription key) or, for
  OpenAI, changing the `base_url` of a config that carries a secret, needs `secrets:use`;
- a secret of another organization is refused like an unknown one, and another organization's
  config is a 404;
- a delete is blocked (403 `in_use_restricted`, 207 `skipped` in bulk) when a realtime agent that
  uses the config is hidden from the caller; a caller who sees the agent may delete it, and the
  agent keeps its definition with the config link cleared.

The voice page itself (the WebSocket) is test_realtime_service.py.
"""

import re
import uuid

import pytest

from fixtures.accounts import role_jwt_client
from helpers.api import ApiClient, assert_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.realtime import (
    OPENAI,
    PROVIDER_IDS,
    REALTIME_PROVIDERS,
    RealtimeProvider,
    assert_field_refused,
    config_body,
    create_config,
    create_realtime_agent,
    create_secret,
)
from helpers.redaction import register_secret

provider_parameters = pytest.mark.parametrize("provider", REALTIME_PROVIDERS, ids=PROVIDER_IDS)


def detail_path(provider: RealtimeProvider, config: dict) -> str:
    return f"{provider.path}{config['id']}/"


def essentials(config: dict) -> dict:
    """The fields a read must repeat from the write that returned the config."""
    names = ("id", "custom_name", "model_name", "api_key_secret_id", "org")
    return {name: config[name] for name in names}


def secret_value() -> str:
    return register_secret(f"voice-{uuid.uuid4()}")


@pytest.fixture(scope="module")
def bound_secret_id(superadmin_client: ApiClient) -> int:
    """A secret of the bootstrap organization, created by the superadmin."""
    return create_secret(superadmin_client, secret_value())


@pytest.fixture(scope="module")
def other_org_secret_id(other_org_superadmin_client: ApiClient) -> int:
    return create_secret(other_org_superadmin_client, secret_value())


@pytest.fixture(scope="module")
def config_deleter_client(superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int):
    """A member who may read and delete configs but has no `agents` permission at all."""
    yield from role_jwt_client(
        superadmin_client,
        anonymous_client,
        org_id,
        "E2E Config Deleter",
        [{"resource_type": "llm_configs", "actions": ["read", "delete"]}],
    )


# Create, read, update, delete


@provider_parameters
def test_config_is_created_with_its_defaults(user_client: ApiClient, org_id: int, provider: RealtimeProvider) -> None:
    body = config_body()
    created = user_client.post(provider.path, json=body, expect=201).json()
    assert created["custom_name"] == body["custom_name"]
    assert created["org"] == org_id
    assert created["api_key_secret_id"] is None
    # The model default applies when the body names no model.
    assert isinstance(created["model_name"], str) and created["model_name"]
    assert created["created_at"]


@provider_parameters
def test_config_reads_back_and_is_listed(user_client: ApiClient, provider: RealtimeProvider) -> None:
    created = create_config(user_client, provider, **{provider.update_field: provider.first_value})
    read_back = user_client.get(detail_path(provider, created)).json()
    assert essentials(read_back) == essentials(created)
    assert read_back[provider.update_field] == provider.first_value
    listed = page_results(user_client.get(provider.path, params={"limit": 1000}).json())
    assert created["id"] in {config["id"] for config in listed}


@provider_parameters
def test_config_is_updated_in_place(user_client: ApiClient, provider: RealtimeProvider) -> None:
    created = create_config(user_client, provider, **{provider.update_field: provider.first_value})
    new_name = f"e2e-voice-renamed-{unique_suffix()}"
    updated = user_client.patch(
        detail_path(provider, created),
        json={"custom_name": new_name, provider.update_field: provider.second_value},
    ).json()
    assert updated["id"] == created["id"]
    assert updated["custom_name"] == new_name
    assert updated[provider.update_field] == provider.second_value
    assert essentials(user_client.get(detail_path(provider, created)).json()) == essentials(updated)


@provider_parameters
def test_config_is_deleted_by_a_role_that_may_delete(
    user_client: ApiClient, superadmin_client: ApiClient, provider: RealtimeProvider
) -> None:
    created = create_config(user_client, provider)
    path = detail_path(provider, created)
    # The test role has no `llm_configs:delete`.
    assert_error(user_client.delete(path, expect=None), 403, "permission_denied")
    assert user_client.get(path).json()["id"] == created["id"]
    superadmin_client.delete(path, expect=204)
    assert_error(user_client.get(path, expect=None), 404, "not_found")


# Validation


@provider_parameters
@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({}, "required"),
        ({"custom_name": ""}, "blank"),
        ({"custom_name": None}, "null"),
        ({"custom_name": "n" * 251}, "max_length"),
    ],
    ids=["missing", "blank", "null", "too-long"],
)
def test_config_name_is_required_and_bounded(
    user_client: ApiClient, provider: RealtimeProvider, body: dict, code: str
) -> None:
    assert_field_refused(user_client.post(provider.path, json=body, expect=None), "custom_name", code)


@provider_parameters
def test_provider_field_the_serializer_refuses_is_named(user_client: ApiClient, provider: RealtimeProvider) -> None:
    response = user_client.post(
        provider.path, json=config_body(**{provider.invalid_field: provider.invalid_value}), expect=None
    )
    assert_field_refused(response, provider.invalid_field, provider.invalid_code)
    # An update is checked the same way and leaves the config as it was.
    created = create_config(user_client, provider)
    refused = user_client.patch(
        detail_path(provider, created), json={provider.invalid_field: provider.invalid_value}, expect=None
    )
    assert_field_refused(refused, provider.invalid_field, provider.invalid_code)
    assert essentials(user_client.get(detail_path(provider, created)).json()) == essentials(created)


@provider_parameters
def test_name_is_unique_per_organization(
    user_client: ApiClient, other_org_superadmin_client: ApiClient, provider: RealtimeProvider
) -> None:
    created = create_config(user_client, provider)
    assert_field_refused(
        user_client.post(provider.path, json={"custom_name": created["custom_name"]}, expect=None),
        "custom_name",
        "unique",
    )
    other = create_config(user_client, provider)
    renamed_onto_taken = user_client.patch(
        detail_path(provider, other), json={"custom_name": created["custom_name"]}, expect=None
    )
    assert_field_refused(renamed_onto_taken, "custom_name", "unique")
    # Saving a config under its own name is not a clash.
    user_client.patch(detail_path(provider, created), json={"custom_name": created["custom_name"]})
    # Another organization may use the same name: nothing in the database forbids it.
    other_org_config = other_org_superadmin_client.post(
        provider.path, json={"custom_name": created["custom_name"]}, expect=201
    ).json()
    assert other_org_config["custom_name"] == created["custom_name"]


def test_openai_transcription_model_must_be_a_catalog_model(user_client: ApiClient) -> None:
    response = user_client.post(
        OPENAI.path, json=config_body(transcription_model_name="no-such-transcription-model"), expect=None
    )
    assert_field_refused(response, "transcription_model_name", "invalid")


def test_openai_config_keeps_its_base_url_and_prompt(user_client: ApiClient) -> None:
    created = create_config(
        user_client, OPENAI, base_url="http://mock-llm:8080", voice_recognition_prompt="Expect e2e words."
    )
    assert created["base_url"] == "http://mock-llm:8080"
    cleared = user_client.patch(detail_path(OPENAI, created), json={"base_url": None}).json()
    assert cleared["base_url"] is None
    assert cleared["voice_recognition_prompt"] == "Expect e2e words."


# Secrets


@provider_parameters
def test_config_is_bound_to_a_secret_by_a_role_with_secrets_use(
    user_client: ApiClient, bound_secret_id: int, provider: RealtimeProvider
) -> None:
    created = create_config(user_client, provider, api_key_secret_id=bound_secret_id)
    assert created["api_key_secret_id"] == bound_secret_id
    unbound = create_config(user_client, provider)
    updated = user_client.patch(detail_path(provider, unbound), json={"api_key_secret_id": bound_secret_id}).json()
    assert updated["api_key_secret_id"] == bound_secret_id


@provider_parameters
def test_unknown_secret_is_refused(user_client: ApiClient, provider: RealtimeProvider) -> None:
    response = user_client.post(provider.path, json=config_body(api_key_secret_id=2_000_000_000), expect=None)
    assert_field_refused(response, "api_key_secret_id", "does_not_exist")


@provider_parameters
def test_secret_of_another_organization_is_refused_like_an_unknown_one(
    user_client: ApiClient, other_org_secret_id: int, provider: RealtimeProvider
) -> None:
    foreign = user_client.post(provider.path, json=config_body(api_key_secret_id=other_org_secret_id), expect=None)
    unknown = user_client.post(provider.path, json=config_body(api_key_secret_id=2_000_000_000), expect=None)
    foreign_error = assert_field_refused(foreign, "api_key_secret_id", "does_not_exist")
    unknown_error = assert_field_refused(unknown, "api_key_secret_id", "does_not_exist")
    assert re.sub(r"\d", "", foreign_error["detail"]) == re.sub(r"\d", "", unknown_error["detail"])


def assert_secret_use_refused(response, field: str) -> None:
    assert_field_refused(response, field, "invalid")


@provider_parameters
def test_secret_binding_needs_secrets_use(
    builder_client: ApiClient, user_client: ApiClient, bound_secret_id: int, provider: RealtimeProvider
) -> None:
    body = config_body(api_key_secret_id=bound_secret_id)
    assert_secret_use_refused(builder_client.post(provider.path, json=body, expect=None), "api_key_secret_id")
    listed = page_results(builder_client.get(provider.path, params={"limit": 1000}).json())
    assert body["custom_name"] not in {config["custom_name"] for config in listed}

    # Without a secret the config is an ordinary write the role may make; binding one later is not.
    plain = builder_client.post(provider.path, json=config_body(), expect=201).json()
    refused = builder_client.patch(
        detail_path(provider, plain), json={"api_key_secret_id": bound_secret_id}, expect=None
    )
    assert_secret_use_refused(refused, "api_key_secret_id")
    assert builder_client.get(detail_path(provider, plain)).json()["api_key_secret_id"] is None

    # Removing a secret is a change of the set of secrets too.
    bound = create_config(user_client, provider, api_key_secret_id=bound_secret_id)
    unbind = builder_client.patch(detail_path(provider, bound), json={"api_key_secret_id": None}, expect=None)
    assert_secret_use_refused(unbind, "api_key_secret_id")
    assert user_client.get(detail_path(provider, bound)).json()["api_key_secret_id"] == bound_secret_id

    # Anything else on a config that carries a secret stays editable.
    renamed = builder_client.patch(detail_path(provider, bound), json={"custom_name": f"e2e-voice-{unique_suffix()}"})
    assert renamed.json()["api_key_secret_id"] == bound_secret_id


def test_openai_transcription_key_needs_secrets_use(builder_client: ApiClient, bound_secret_id: int) -> None:
    response = builder_client.post(
        OPENAI.path, json=config_body(transcription_api_key_secret_id=bound_secret_id), expect=None
    )
    assert_secret_use_refused(response, "transcription_api_key_secret_id")


def test_openai_base_url_of_a_config_with_a_secret_needs_secrets_use(
    builder_client: ApiClient, user_client: ApiClient, bound_secret_id: int
) -> None:
    # The realtime service sends the key to `base_url`, so moving it is a use of the secret.
    carrying = create_config(user_client, OPENAI, api_key_secret_id=bound_secret_id, base_url="http://mock-llm:8080")
    refused = builder_client.patch(
        detail_path(OPENAI, carrying), json={"base_url": "http://elsewhere.invalid"}, expect=None
    )
    assert_secret_use_refused(refused, "base_url")
    assert user_client.get(detail_path(OPENAI, carrying)).json()["base_url"] == "http://mock-llm:8080"
    # A config that carries no secret may point anywhere.
    plain = builder_client.post(OPENAI.path, json=config_body(), expect=201).json()
    moved = builder_client.patch(detail_path(OPENAI, plain), json={"base_url": "http://elsewhere.invalid"}).json()
    assert moved["base_url"] == "http://elsewhere.invalid"


# Another organization


@provider_parameters
def test_other_organization_does_not_see_the_config(
    user_client: ApiClient, other_org_superadmin_client: ApiClient, provider: RealtimeProvider
) -> None:
    created = create_config(user_client, provider)
    path = detail_path(provider, created)
    assert_error(other_org_superadmin_client.get(path, expect=None), 404, "not_found")
    takeover = other_org_superadmin_client.patch(path, json={"custom_name": "taken-over"}, expect=None)
    assert_error(takeover, 404, "not_found")
    assert_error(other_org_superadmin_client.delete(path, expect=None), 404, "not_found")
    listed = page_results(other_org_superadmin_client.get(provider.path, params={"limit": 1000}).json())
    assert created["id"] not in {config["id"] for config in listed}
    assert essentials(user_client.get(path).json()) == essentials(created)


# A config used by a realtime agent


@provider_parameters
def test_config_used_by_a_visible_agent_is_deleted_and_the_agent_keeps_no_link(
    user_client: ApiClient, superadmin_client: ApiClient, provider: RealtimeProvider
) -> None:
    config = create_config(user_client, provider)
    agent = create_realtime_agent(user_client, provider, config["id"])
    assert agent[provider.agent_config_field] == config["id"]

    superadmin_client.delete(detail_path(provider, config), expect=204)

    stored = user_client.get(f"/api/realtime-agent-definitions/{agent['agent_definition']}/").json()
    assert stored[provider.agent_config_field] is None


@provider_parameters
def test_config_used_by_a_hidden_agent_cannot_be_deleted(
    user_client: ApiClient, config_deleter_client: ApiClient, provider: RealtimeProvider
) -> None:
    config = create_config(user_client, provider)
    agent = create_realtime_agent(user_client, provider, config["id"])
    path = detail_path(provider, config)

    # The caller may delete configs but cannot see the agents: the rule is on the row, so it
    # is its own code and not a permission error.
    assert_error(config_deleter_client.delete(path, expect=None), 403, "in_use_restricted")

    bulk = config_deleter_client.post(f"{provider.path}bulk-delete/", json={"ids": [config["id"]]}, expect=207).json()
    assert bulk["deleted_ids"] == []
    assert bulk["skipped"] == [{"id": config["id"], "reason": "in_use_restricted"}]

    assert user_client.get(path).json()["id"] == config["id"]
    stored = user_client.get(f"/api/realtime-agent-definitions/{agent['agent_definition']}/").json()
    assert stored[provider.agent_config_field] == config["id"]


@provider_parameters
def test_config_nobody_uses_is_deleted_by_the_restricted_caller(
    user_client: ApiClient, config_deleter_client: ApiClient, provider: RealtimeProvider
) -> None:
    config = create_config(user_client, provider)
    config_deleter_client.delete(detail_path(provider, config), expect=204)
    assert_error(user_client.get(detail_path(provider, config), expect=None), 404, "not_found")


def test_agent_names_at_most_one_provider_config(user_client: ApiClient) -> None:
    agent = create_realtime_agent(user_client)
    configs = {
        provider.agent_config_field: create_config(user_client, provider)["id"] for provider in REALTIME_PROVIDERS
    }
    two_configs = {key: configs[key] for key in ("openai_config", "gemini_config")}
    response = user_client.patch(
        f"/api/realtime-agent-definitions/{agent['agent_definition']}/", json=two_configs, expect=None
    )
    # A rule of the whole definition: it names no single field.
    assert assert_error(response, 400, "invalid")["attr"] is None
    stored = user_client.get(f"/api/realtime-agent-definitions/{agent['agent_definition']}/").json()
    assert [stored[field] for field in configs] == [None, None, None]
