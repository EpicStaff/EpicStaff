"""Error contract of the naive and graph `suggest-search-params` endpoints.

The frontend branches on `code` in the standard `{type, errors}` envelope, so each
failure the user can fix has its own code. Only the knowledge
service client is replaced; the database, views and exception handler run for real.
"""

from unittest.mock import patch

import pytest
from django.urls import reverse
from rest_framework import status

from tables.clients.errors import ClientBadGatewayError
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel, Provider
from knowledge.models import BaseRagType, GraphRag, SourceCollection
from tests.error_envelope import error_codes
from tests.rbac_cross_org_fixtures import beta  # noqa: F401

pytestmark = pytest.mark.django_db

NAIVE_URL = reverse("naive-rag-suggest-search-params")
GRAPH_URL = reverse("graph-rag-suggest-search-params")
KNOWLEDGE_CLIENT_PATH = (
    "knowledge.services.collection_management_service.KnowledgeClient"
)


@pytest.fixture
def knowledge_client():
    with patch(KNOWLEDGE_CLIENT_PATH) as client_class:
        yield client_class.return_value.__enter__.return_value


@pytest.fixture
def llm_config(default_org):
    provider, _ = Provider.objects.get_or_create(name="openai")
    model, _ = LLMModel.objects.get_or_create(
        name="gpt-4o", defaults={"llm_provider": provider}
    )
    yield LLMConfig.objects.create(custom_name="graph-llm", model=model, org=default_org)


@pytest.fixture
def embedder_config(default_org):
    provider, _ = Provider.objects.get_or_create(name="openai")
    model, _ = EmbeddingModel.objects.get_or_create(
        name="text-embedding-3-small", defaults={"embedding_provider": provider}
    )
    yield EmbeddingConfig.objects.create(
        custom_name="graph-embedder", model=model, org=default_org
    )


def _create_graph_rag(org, llm, rag_status, embedder=None) -> SourceCollection:
    collection = SourceCollection.objects.create(collection_name="Graph", org=org)
    base_rag_type = BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.GRAPH
    )
    GraphRag.objects.create(
        base_rag_type=base_rag_type,
        llm=llm,
        embedder=embedder,
        rag_status=rag_status,
    )
    return collection


def _post_graph(auth_client, collection):
    return auth_client.post(
        GRAPH_URL,
        {"knowledge_collection_id": collection.collection_id, "search_method": "basic"},
        format="json",
    )


def test_naive_rag_not_indexed_returns_index_not_ready(auth_client, source_collection, naive_rag):
    response = auth_client.post(
        NAIVE_URL, {"knowledge_collection_id": source_collection.collection_id}, format="json"
    )

    assert response.status_code == status.HTTP_409_CONFLICT
    assert error_codes(response.json()) == ["rag_index_not_ready"]


@pytest.mark.parametrize(
    ("has_llm", "delete_llm", "has_embedder", "rag_status", "expected_code"),
    [
        (True, False, True, GraphRag.GraphRagStatus.PROCESSING, "rag_index_not_ready"),
        (True, True, True, GraphRag.GraphRagStatus.COMPLETED, "graph_rag_llm_not_configured"),
        # A missing LLM is reported before the index status.
        (False, False, True, GraphRag.GraphRagStatus.NEW, "graph_rag_llm_not_configured"),
        (True, False, False, GraphRag.GraphRagStatus.NEW, "graph_rag_embedder_not_configured"),
        (False, False, False, GraphRag.GraphRagStatus.NEW, "graph_rag_llm_and_embedder_not_configured"),
    ],
    ids=["not-indexed", "llm-purged", "no-llm", "no-embedder", "no-llm-no-embedder"],
)
def test_graph_rag_not_ready_returns_its_code_without_calling_the_knowledge_service(
    auth_client, default_org, llm_config, embedder_config, knowledge_client,
    has_llm, delete_llm, has_embedder, rag_status, expected_code,
):
    collection = _create_graph_rag(
        default_org,
        llm_config if has_llm else None,
        rag_status,
        embedder=embedder_config if has_embedder else None,
    )
    if delete_llm:
        # The base manager deletes for good, as a purge does.
        type(llm_config)._base_manager.filter(pk=llm_config.pk).delete()

    response = _post_graph(auth_client, collection)

    assert response.status_code == status.HTTP_409_CONFLICT
    assert error_codes(response.json()) == [expected_code]
    knowledge_client.metrics.assert_not_called()


def test_graph_rag_metrics_unavailable_returns_retryable_rag_error(
    auth_client, default_org, llm_config, embedder_config, knowledge_client
):
    collection = _create_graph_rag(
        default_org, llm_config, GraphRag.GraphRagStatus.COMPLETED, embedder=embedder_config
    )
    knowledge_client.metrics.side_effect = ClientBadGatewayError("upstream 500")

    response = _post_graph(auth_client, collection)

    assert response.status_code == status.HTTP_409_CONFLICT
    assert error_codes(response.json()) == ["rag_error"]
    assert "upstream 500" not in response.content.decode()


def test_graph_rag_ready_with_llm_returns_suggested_params(
    auth_client, default_org, llm_config, embedder_config, knowledge_client
):
    collection = _create_graph_rag(
        default_org,
        llm_config,
        GraphRag.GraphRagStatus.COMPLETED,
        embedder=embedder_config,
    )
    knowledge_client.metrics.return_value = {"total_chunks": 50, "avg_chunk_size": 300.0}

    response = _post_graph(auth_client, collection)

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["metrics"] == {
        "total_documents": 0,
        "total_chunks": 50,
        "avg_chunk_size": 300.0,
    }
    assert body["resolved_llm_name"] == "gpt-4o"
    assert body["suggested_params"] == {
        "search_method": "basic",
        "prompt": None,
        "k": 5,
        "max_context_tokens": body["safe_token_budget"],
    }


def test_graph_rag_in_another_org_returns_404_without_revealing_llm_state(
    auth_client, beta, knowledge_client  # noqa: F811
):
    collection = _create_graph_rag(beta, None, GraphRag.GraphRagStatus.COMPLETED)

    response = _post_graph(auth_client, collection)

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["errors"][0]["code"] == "not_found"
    knowledge_client.metrics.assert_not_called()


@pytest.mark.parametrize(
    ("url", "extra_body", "expected_code"),
    [
        (NAIVE_URL, {}, "naive_rag_not_found"),
        (GRAPH_URL, {"search_method": "basic"}, "graph_rag_not_found"),
    ],
)
def test_collection_without_rag_returns_rag_not_found(
    auth_client, source_collection, url, extra_body, expected_code
):
    response = auth_client.post(
        url,
        {"knowledge_collection_id": source_collection.collection_id, **extra_body},
        format="json",
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["errors"][0]["code"] == expected_code


@pytest.mark.parametrize(
    ("url", "body", "expected"),
    [
        (
            NAIVE_URL,
            {"knowledge_collection_id": 0, "unexpected": 1},
            [("knowledge_collection_id", "greater_than"), ("unexpected", "extra_forbidden")],
        ),
        (NAIVE_URL, {}, [("knowledge_collection_id", "missing")]),
        (
            GRAPH_URL,
            {"knowledge_collection_id": 1, "search_method": "no-such-method"},
            [("search_method", "literal_error")],
        ),
    ],
    ids=["naive-bad-fields", "naive-missing-field", "graph-unknown-method"],
)
def test_an_invalid_body_names_each_field_with_its_validation_code(auth_client, url, body, expected):
    response = auth_client.post(url, body, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert sorted((item["attr"], item["code"]) for item in response.json()["errors"]) == expected


@pytest.mark.parametrize("url", [NAIVE_URL, GRAPH_URL], ids=["naive", "graph"])
def test_a_body_that_is_not_an_object_is_400(auth_client, url):
    response = auth_client.post(url, [1, 2], format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["errors"] == [
        {
            "code": "invalid",
            "detail": "Request body must be a JSON object.",
            "attr": None,
            "context": None,
        }
    ]
