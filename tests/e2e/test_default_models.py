"""Default models of an organization: `GET` / `PUT /api/default-models/`.

Each organization has one row of default model configs (agent LLM, Flow Assistant LLM,
Classification Decision Table LLM, embedding, voice and transcription). Any member reads it;
writing needs `llm_configs:update`. A config of another organization cannot be set (400
`does_not_exist`, like a missing id),
and deleting a config that is a default clears that default (the foreign key is SET_NULL).

These run in the second organization (`other_org`), which starts with no defaults, so nothing
here changes the bootstrap organization's defaults that other tests and the UI read.

Not covered here: running an entity on its organization's default (`use_default_llm_config`,
ai_models/default_model_config.py), which is resolved when a run starts.
"""

import pytest

from helpers.api import ApiClient, assert_error
from helpers.bootstrap import unique_suffix

DEFAULT_MODELS_PATH = "/api/default-models/"
CONFIG_FIELDS = (
    "agent_llm_config",
    "flow_assistant_llm_config",
    "cdt_llm_config",
    "embedding_config",
    "voice_llm_config",
    "transcription_llm_config",
)


def create_llm_config(client: ApiClient) -> dict:
    return client.post(
        "/api/llm-configs/",
        json={
            "custom_name": f"e2e-default-llm-{unique_suffix()}",
            "provider": "openai",
            "model_name": "gpt-4o",
        },
        expect=201,
    ).json()


@pytest.fixture(scope="module")
def initial_defaults(other_org_superadmin_client: ApiClient) -> dict:
    """The row as first read: loading it creates an empty one."""
    return other_org_superadmin_client.get(DEFAULT_MODELS_PATH).json()


@pytest.fixture(scope="module")
def agent_config(other_org_superadmin_client: ApiClient, initial_defaults: dict) -> dict:
    return create_llm_config(other_org_superadmin_client)


@pytest.fixture(scope="module")
def assistant_config(other_org_superadmin_client: ApiClient, initial_defaults: dict) -> dict:
    return create_llm_config(other_org_superadmin_client)


@pytest.fixture(scope="module")
def embedding_config(other_org_superadmin_client: ApiClient, initial_defaults: dict) -> dict:
    return other_org_superadmin_client.post(
        "/api/embedding-configs/",
        json={
            "custom_name": f"e2e-default-embedding-{unique_suffix()}",
            "provider": "openai",
            "model_name": "text-embedding-3-small",
        },
        expect=201,
    ).json()


def test_organization_starts_with_no_defaults(initial_defaults: dict) -> None:
    assert {field: initial_defaults[field] for field in CONFIG_FIELDS} == dict.fromkeys(CONFIG_FIELDS)
    assert isinstance(initial_defaults["id"], int)
    # The organization is implied by the request; the row does not expose it.
    assert "org" not in initial_defaults


def test_defaults_are_set_and_read_back(
    other_org_superadmin_client: ApiClient, agent_config: dict, assistant_config: dict, embedding_config: dict
) -> None:
    body = {
        "agent_llm_config": agent_config["id"],
        "flow_assistant_llm_config": assistant_config["id"],
        "embedding_config": embedding_config["id"],
    }
    updated = other_org_superadmin_client.put(DEFAULT_MODELS_PATH, json=body).json()
    expected = {**dict.fromkeys(CONFIG_FIELDS), **body}
    assert {field: updated[field] for field in CONFIG_FIELDS} == expected
    read_back = other_org_superadmin_client.get(DEFAULT_MODELS_PATH).json()
    assert {field: read_back[field] for field in CONFIG_FIELDS} == expected
    assert read_back["id"] == updated["id"]


def test_put_leaves_the_fields_it_omits(
    other_org_superadmin_client: ApiClient, agent_config: dict, assistant_config: dict, embedding_config: dict
) -> None:
    other_org_superadmin_client.put(
        DEFAULT_MODELS_PATH,
        json={"agent_llm_config": agent_config["id"], "embedding_config": embedding_config["id"]},
    )
    switched = {"agent_llm_config": assistant_config["id"]}
    changed = other_org_superadmin_client.put(DEFAULT_MODELS_PATH, json=switched).json()
    assert changed["agent_llm_config"] == assistant_config["id"]
    assert changed["embedding_config"] == embedding_config["id"]


def test_default_is_cleared_with_null(other_org_superadmin_client: ApiClient, agent_config: dict) -> None:
    other_org_superadmin_client.put(DEFAULT_MODELS_PATH, json={"agent_llm_config": agent_config["id"]})
    cleared = other_org_superadmin_client.put(DEFAULT_MODELS_PATH, json={"agent_llm_config": None}).json()
    assert cleared["agent_llm_config"] is None
    assert other_org_superadmin_client.get(DEFAULT_MODELS_PATH).json()["agent_llm_config"] is None


def test_config_of_another_organization_cannot_be_a_default(
    other_org_superadmin_client: ApiClient, e2e_llm_config: dict
) -> None:
    before = other_org_superadmin_client.get(DEFAULT_MODELS_PATH).json()
    response = other_org_superadmin_client.put(
        DEFAULT_MODELS_PATH, json={"agent_llm_config": e2e_llm_config["id"]}, expect=None
    )
    # Refused exactly like a missing id: another organization's config is never revealed.
    assert assert_error(response, 400, "does_not_exist")["attr"] == "agent_llm_config"
    assert other_org_superadmin_client.get(DEFAULT_MODELS_PATH).json() == before


def test_missing_config_cannot_be_a_default(other_org_superadmin_client: ApiClient) -> None:
    response = other_org_superadmin_client.put(
        DEFAULT_MODELS_PATH, json={"cdt_llm_config": 2_000_000_000}, expect=None
    )
    assert assert_error(response, 400, "does_not_exist")["attr"] == "cdt_llm_config"


def test_deleting_a_default_config_clears_the_default(other_org_superadmin_client: ApiClient) -> None:
    config = create_llm_config(other_org_superadmin_client)
    other_org_superadmin_client.put(DEFAULT_MODELS_PATH, json={"flow_assistant_llm_config": config["id"]})
    other_org_superadmin_client.delete(f"/api/llm-configs/{config['id']}/", expect=204)
    assert other_org_superadmin_client.get(DEFAULT_MODELS_PATH).json()["flow_assistant_llm_config"] is None


def test_member_without_update_reads_but_cannot_write(viewer_client: ApiClient) -> None:
    body = viewer_client.get(DEFAULT_MODELS_PATH).json()
    assert set(CONFIG_FIELDS) <= body.keys()
    refused = viewer_client.put(DEFAULT_MODELS_PATH, json={"agent_llm_config": None}, expect=None)
    assert_error(refused, 403, "permission_denied")
