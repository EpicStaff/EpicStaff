"""Default models of an organization: `GET` / `PUT /api/default-models/`.

Each organization has one row of default model configs (agent LLM, tool-call LLM, memory LLM and
embedding, project manager LLM, voice and transcription). Any member reads it; writing needs
`llm_configs:update`. A config of another organization cannot be set (400, like a missing id),
and deleting a config that is a default clears that default (the foreign key is SET_NULL).

These run in the second organization (`other_org`), which starts with no defaults, so nothing
here changes the bootstrap organization's defaults that other tests and the UI read.

Not covered here: running a node without an explicit model. No flow node falls back to a default
model at run time: the defaults preselect a model in the config forms, and the only server-side
reader is the Flow Assistant (it uses the organization's default agent LLM when it has none of
its own, tables/services/flow_assistant/service.py), which needs a structured-output reply the
mock LLM cannot give.
"""

import pytest

from helpers.api import ApiClient, assert_error
from helpers.bootstrap import unique_suffix

DEFAULT_MODELS_PATH = "/api/default-models/"
CONFIG_FIELDS = (
    "agent_llm_config",
    "agent_fcm_llm_config",
    "voice_llm_config",
    "transcription_llm_config",
    "project_manager_llm_config",
    "memory_embedding_config",
    "memory_llm_config",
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
def memory_config(other_org_superadmin_client: ApiClient, initial_defaults: dict) -> dict:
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
    other_org_superadmin_client: ApiClient, agent_config: dict, memory_config: dict, embedding_config: dict
) -> None:
    body = {
        "agent_llm_config": agent_config["id"],
        "memory_llm_config": memory_config["id"],
        "memory_embedding_config": embedding_config["id"],
    }
    updated = other_org_superadmin_client.put(DEFAULT_MODELS_PATH, json=body).json()
    expected = {**dict.fromkeys(CONFIG_FIELDS), **body}
    assert {field: updated[field] for field in CONFIG_FIELDS} == expected
    read_back = other_org_superadmin_client.get(DEFAULT_MODELS_PATH).json()
    assert {field: read_back[field] for field in CONFIG_FIELDS} == expected
    assert read_back["id"] == updated["id"]


def test_put_leaves_the_fields_it_omits(
    other_org_superadmin_client: ApiClient, agent_config: dict, memory_config: dict, embedding_config: dict
) -> None:
    other_org_superadmin_client.put(
        DEFAULT_MODELS_PATH,
        json={"agent_llm_config": agent_config["id"], "memory_embedding_config": embedding_config["id"]},
    )
    switched = {"agent_llm_config": memory_config["id"]}
    changed = other_org_superadmin_client.put(DEFAULT_MODELS_PATH, json=switched).json()
    assert changed["agent_llm_config"] == memory_config["id"]
    assert changed["memory_embedding_config"] == embedding_config["id"]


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
    # The view returns the serializer's errors as they are, keyed by field (no error envelope).
    assert response.status_code == 400, response.text
    assert "agent_llm_config" in response.json()
    assert other_org_superadmin_client.get(DEFAULT_MODELS_PATH).json() == before


def test_missing_config_cannot_be_a_default(other_org_superadmin_client: ApiClient) -> None:
    response = other_org_superadmin_client.put(
        DEFAULT_MODELS_PATH, json={"memory_llm_config": 2_000_000_000}, expect=None
    )
    assert response.status_code == 400, response.text
    assert "memory_llm_config" in response.json()


def test_deleting_a_default_config_clears_the_default(other_org_superadmin_client: ApiClient) -> None:
    config = create_llm_config(other_org_superadmin_client)
    other_org_superadmin_client.put(DEFAULT_MODELS_PATH, json={"agent_fcm_llm_config": config["id"]})
    other_org_superadmin_client.delete(f"/api/llm-configs/{config['id']}/", expect=204)
    assert other_org_superadmin_client.get(DEFAULT_MODELS_PATH).json()["agent_fcm_llm_config"] is None


def test_member_without_update_reads_but_cannot_write(viewer_client: ApiClient) -> None:
    body = viewer_client.get(DEFAULT_MODELS_PATH).json()
    assert set(CONFIG_FIELDS) <= body.keys()
    refused = viewer_client.put(DEFAULT_MODELS_PATH, json={"agent_llm_config": None}, expect=None)
    assert_error(refused, 403, "permission_denied")
