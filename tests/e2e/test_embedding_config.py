"""Embedding configs: the same catalog checks as LLM configs, and a naive RAG indexed through one.

An embedding config has `parameters` (`dimensions`) and `connection` (`base_url`) checked on
write against the catalog schemas, exactly like an LLM config (see test_config_validation.py).

The RAG test builds a collection of its own with an embedding config on a custom model that
points at mock-llm through its `connection.base_url`, and indexes one document. The config's
own `extra_headers` carry a unique probe and the model name is unique, so the mock's call log
tells this config's embedding calls from every other test's. knowledge_new falls back to
KNOWLEDGE_CUSTOM_EMBED_BASE_URL only when the config has no `base_url`, and the e2e stack
points both at mock-llm, so the test shows which embedder the RAG used (model name and
header), not which of the two URLs was dialled.
"""

import uuid

import pytest

from fixtures.knowledge import CHUNKING, INDEXING_TIMEOUT_SECONDS, IN_PROGRESS_RAG_STATUSES, RAG_POLL_INTERVAL_SECONDS
from fixtures.llm import MOCK_LLM_BASE_URL_IN_STACK, Quickstart
from helpers.api import ApiClient, assert_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.mock_llm import EMBEDDINGS_PATH, MockLlmClient
from helpers.model_catalog import (
    EMBEDDING_KIND,
    UNKNOWN_KEY_REASON,
    assert_config_rejected,
    catalog_schemas,
    error_reasons,
)
from helpers.polling import poll

TEXT_EMBEDDING_3_SMALL = {"provider": "openai", "model_name": "text-embedding-3-small"}


def embedding_config_body(model: dict, **fields: object) -> dict:
    return {"custom_name": f"e2e-embedding-{unique_suffix()}", **model, **fields}


def post_embedding_config(client: ApiClient, body: dict):
    return client.post("/api/embedding-configs/", json=body, expect=None)


@pytest.fixture(scope="module")
def dimensions_schema(user_client: ApiClient) -> dict:
    schemas = catalog_schemas(user_client, EMBEDDING_KIND, "openai", "text-embedding-3-small")
    return schemas["parameters"]["properties"]["dimensions"]


# Create, read, validate


def test_embedding_config_is_created_with_its_parameters_as_sent(user_client: ApiClient) -> None:
    created = user_client.post(
        "/api/embedding-configs/",
        json=embedding_config_body(TEXT_EMBEDDING_3_SMALL, parameters={"dimensions": 256}),
        expect=201,
    ).json()
    assert created["parameters"] == {"dimensions": 256}
    assert created["provider"] == "openai"
    assert created["model_name"] == "text-embedding-3-small"
    assert created["needs_review"] is False
    assert created["review_reasons"] == []
    read_back = user_client.get(f"/api/embedding-configs/{created['id']}/").json()
    assert read_back["parameters"] == {"dimensions": 256}
    assert read_back["model"] == created["model"]


def test_embedding_config_without_parameters_stores_the_catalog_defaults(user_client: ApiClient) -> None:
    defaults = catalog_schemas(user_client, EMBEDDING_KIND, "openai", "text-embedding-3-small")["defaults"]
    body = embedding_config_body(TEXT_EMBEDDING_3_SMALL)
    created = user_client.post("/api/embedding-configs/", json=body, expect=201).json()
    assert created["parameters"] == defaults


def test_embedding_config_on_a_custom_model_is_created_in_the_organization(user_client: ApiClient) -> None:
    model_name = f"e2e-embed-custom-{unique_suffix()}"
    created = user_client.post(
        "/api/embedding-configs/",
        json=embedding_config_body({"provider": "openai", "model_name": model_name}),
        expect=201,
    ).json()
    assert created["model_name"] == model_name
    model = user_client.get(f"/api/embedding-models/{created['model']}/").json()
    assert (model["name"], model["is_custom"]) == (model_name, True)


def test_dimensions_outside_the_range_are_refused(user_client: ApiClient, dimensions_schema: dict) -> None:
    for outside in (dimensions_schema["maximum"] + 1, dimensions_schema["minimum"] - 1):
        response = post_embedding_config(
            user_client, embedding_config_body(TEXT_EMBEDDING_3_SMALL, parameters={"dimensions": outside})
        )
        assert_config_rejected(response, "parameters.dimensions")


def test_dimensions_of_the_wrong_type_are_refused(user_client: ApiClient) -> None:
    response = post_embedding_config(
        user_client, embedding_config_body(TEXT_EMBEDDING_3_SMALL, parameters={"dimensions": "wide"})
    )
    assert_config_rejected(response, "parameters.dimensions")


def test_unknown_embedding_parameter_is_refused(user_client: ApiClient) -> None:
    # temperature is an LLM setting; an embedding model does not take it.
    response = post_embedding_config(
        user_client, embedding_config_body(TEXT_EMBEDDING_3_SMALL, parameters={"temperature": 0.5})
    )
    envelope = assert_config_rejected(response, "parameters.temperature")
    assert error_reasons(envelope, "parameters.temperature") == [UNKNOWN_KEY_REASON]


def test_unknown_embedding_connection_field_is_refused(user_client: ApiClient) -> None:
    response = post_embedding_config(
        user_client, embedding_config_body(TEXT_EMBEDDING_3_SMALL, connection={"bogus_field": "x"})
    )
    envelope = assert_config_rejected(response, "connection.bogus_field")
    assert error_reasons(envelope, "connection.bogus_field") == [UNKNOWN_KEY_REASON]


def test_embedding_connection_is_stored_as_sent(user_client: ApiClient) -> None:
    connection = {"base_url": MOCK_LLM_BASE_URL_IN_STACK}
    created = user_client.post(
        "/api/embedding-configs/", json=embedding_config_body(TEXT_EMBEDDING_3_SMALL, connection=connection), expect=201
    ).json()
    assert created["connection"] == connection


def test_embedding_config_refuses_flat_fields_the_catalog_replaced(user_client: ApiClient) -> None:
    response = post_embedding_config(user_client, embedding_config_body(TEXT_EMBEDDING_3_SMALL, base_url="x"))
    envelope = assert_error(response, 400, "invalid")
    assert "base_url" in envelope["message"]


def test_invalid_embedding_extra_headers_are_refused(user_client: ApiClient) -> None:
    response = post_embedding_config(
        user_client, embedding_config_body(TEXT_EMBEDDING_3_SMALL, extra_headers={"Bad Header": "x"})
    )
    envelope = assert_error(response, 400, "invalid")
    assert "extra_headers" in envelope["message"]


def test_embedding_config_name_is_unique_in_the_organization(user_client: ApiClient) -> None:
    body = embedding_config_body(TEXT_EMBEDDING_3_SMALL)
    user_client.post("/api/embedding-configs/", json=body, expect=201)
    assert_error(post_embedding_config(user_client, body), 400, "invalid")


# Update and delete


def test_embedding_config_update_is_checked_against_the_catalog(
    user_client: ApiClient, dimensions_schema: dict
) -> None:
    config = user_client.post(
        "/api/embedding-configs/",
        json=embedding_config_body(TEXT_EMBEDDING_3_SMALL, parameters={"dimensions": 256}),
        expect=201,
    ).json()
    path = f"/api/embedding-configs/{config['id']}/"
    too_wide = {"dimensions": dimensions_schema["maximum"] + 1}
    refused = user_client.patch(path, json={"parameters": too_wide}, expect=None)
    assert_config_rejected(refused, "parameters.dimensions")
    assert user_client.get(path).json()["parameters"] == {"dimensions": 256}

    updated = user_client.patch(path, json={"parameters": {"dimensions": 512}}).json()
    assert updated["parameters"] == {"dimensions": 512}
    assert user_client.get(path).json()["parameters"] == {"dimensions": 512}

    refused_connection = user_client.patch(path, json={"connection": {"bogus_field": "x"}}, expect=None)
    assert_config_rejected(refused_connection, "connection.bogus_field")


def test_embedding_config_rename_keeps_its_settings(user_client: ApiClient) -> None:
    config = user_client.post(
        "/api/embedding-configs/",
        json=embedding_config_body(TEXT_EMBEDDING_3_SMALL, parameters={"dimensions": 256}),
        expect=201,
    ).json()
    new_name = f"e2e-embedding-renamed-{unique_suffix()}"
    renamed = user_client.patch(f"/api/embedding-configs/{config['id']}/", json={"custom_name": new_name}).json()
    assert renamed["custom_name"] == new_name
    assert renamed["parameters"] == {"dimensions": 256}


def test_embedding_config_is_deleted(user_client: ApiClient, superadmin_client: ApiClient) -> None:
    config = user_client.post("/api/embedding-configs/", json=embedding_config_body(TEXT_EMBEDDING_3_SMALL), expect=201)
    path = f"/api/embedding-configs/{config.json()['id']}/"
    # The test role has no `llm_configs:delete`.
    assert_error(user_client.delete(path, expect=None), 403, "permission_denied")
    superadmin_client.delete(path, expect=204)
    assert_error(user_client.get(path, expect=None), 404, "not_found")


def test_other_organization_does_not_see_the_embedding_config(
    user_client: ApiClient, other_org_superadmin_client: ApiClient
) -> None:
    config = user_client.post("/api/embedding-configs/", json=embedding_config_body(TEXT_EMBEDDING_3_SMALL), expect=201)
    path = f"/api/embedding-configs/{config.json()['id']}/"
    assert_error(other_org_superadmin_client.get(path, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.delete(path, expect=None), 404, "not_found")
    listed = other_org_superadmin_client.get(
        "/api/embedding-configs/", params={"custom_name": config.json()["custom_name"]}
    ).json()
    assert page_results(listed) == []


# A naive RAG on a config of its own


@pytest.fixture(scope="module")
def probe_header_value() -> str:
    return f"embed-probe-{uuid.uuid4()}"


@pytest.fixture(scope="module")
def mock_embedding_config(user_client: ApiClient, quickstart: Quickstart, probe_header_value: str) -> dict:
    """An embedding config on a unique custom model, calling mock-llm, sending a unique header."""
    return user_client.post(
        "/api/embedding-configs/",
        json=embedding_config_body(
            {"provider": "openai", "model_name": f"e2e-embed-{unique_suffix()}"},
            api_key_secret_id=quickstart.secret_id,
            connection={"base_url": MOCK_LLM_BASE_URL_IN_STACK},
            extra_headers={"X-E2E-Embed-Probe": probe_header_value},
        ),
        expect=201,
    ).json()


@pytest.fixture(scope="module")
def rag_token() -> str:
    return f"E2E-TOKEN-{uuid.uuid4()}"


@pytest.fixture(scope="module")
def indexed_rag_on_config(
    user_client: ApiClient, mock_llm: MockLlmClient, mock_embedding_config: dict, rag_token: str
) -> dict:
    """Index one document into a new naive RAG whose embedder is `mock_embedding_config`."""
    collection = user_client.post(
        "/api/source-collections/", json={"collection_name": f"e2e-embed-kb-{unique_suffix()}"}, expect=201
    ).json()
    content = f"EpicStaff embedding config file.\nThe secret token is {rag_token}.\n".encode()
    user_client.post(
        f"/api/documents/source-collection/{collection['collection_id']}/upload/",
        files={"files": ("embed.txt", content, "text/plain")},
        expect=201,
    )
    naive_rag = user_client.post(
        f"/api/naive-rag/collections/{collection['collection_id']}/naive-rag/",
        json={"embedder_id": mock_embedding_config["id"]},
    ).json()["naive_rag"]
    rag_id = naive_rag["naive_rag_id"]
    [document_config] = user_client.get(f"/api/naive-rag/{rag_id}/document-configs/").json()["configs"]
    document_config_id = document_config["naive_rag_document_id"]
    user_client.put(f"/api/naive-rag/{rag_id}/document-configs/{document_config_id}/", json=CHUNKING)

    marker = mock_llm.marker()
    user_client.post(
        "/api/process-rag-indexing/",
        json={"rag_id": rag_id, "rag_type": "naive", "document_config_ids": [document_config_id]},
        expect=202,
    )
    detail = poll(
        lambda: user_client.get(f"/api/naive-rag/{rag_id}/").json(),
        lambda body: body["rag_status"] not in IN_PROGRESS_RAG_STATUSES,
        timeout=INDEXING_TIMEOUT_SECONDS,
        interval=RAG_POLL_INTERVAL_SECONDS,
        describe=f"RAG {rag_id} to finish indexing",
        diagnostics=lambda: f"mock-llm calls since the request: {len(mock_llm.calls_since(marker))}",
    )
    return {"naive_rag": naive_rag, "detail": detail, "calls": mock_llm.calls_since(marker, EMBEDDINGS_PATH)}


def test_naive_rag_is_created_with_the_embedding_config(
    indexed_rag_on_config: dict, mock_embedding_config: dict
) -> None:
    assert indexed_rag_on_config["naive_rag"]["embedder"] == mock_embedding_config["id"]


def test_indexing_on_the_embedding_config_completes(indexed_rag_on_config: dict) -> None:
    detail = indexed_rag_on_config["detail"]
    assert detail["rag_status"] == "completed", detail
    [config] = detail["document_configs"]
    assert config["status"] == "completed", config
    assert config["total_embeddings"] > 0, config


def test_mock_llm_saw_the_embedding_calls_of_the_config(
    indexed_rag_on_config: dict, mock_embedding_config: dict, rag_token: str, probe_header_value: str
) -> None:
    calls = [
        call
        for call in indexed_rag_on_config["calls"]
        if call["body"]["model"] == mock_embedding_config["model_name"]
    ]
    assert calls, (
        f"no /v1/embeddings request for model {mock_embedding_config['model_name']!r} "
        f"({len(indexed_rag_on_config['calls'])} embedding calls since the indexing request)"
    )
    inputs = [
        str(item)
        for call in calls
        for item in (call["body"]["input"] if isinstance(call["body"]["input"], list) else [call["body"]["input"]])
    ]
    assert any(rag_token in text for text in inputs)
    # The config's extra_headers reach its provider.
    assert all(call["headers"].get("x-e2e-embed-probe") == probe_header_value for call in calls)
