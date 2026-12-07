"""Permissions of the GraphRag create-or-update endpoint.

Creating a collection's GraphRag needs CREATE; changing an existing one needs UPDATE as
well. A collection of another organization is 404.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from rbac.models.enums import Permission, ResourceType
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel, Provider
from tables.models.knowledge_models import (
    BaseRagType,
    GraphRag,
    SourceCollection,
)
from tests.api_tests.role_grant_clients import FULL_CRUD, client_with_grants
from tests.rbac_cross_org_fixtures import beta  # noqa: F401

pytestmark = pytest.mark.django_db


# --- Fixtures ---


@pytest.fixture
def openai_provider_fixture(db):
    """Get or create the OpenAI provider for test models."""
    provider, _ = Provider.objects.get_or_create(name="openai")
    return provider


@pytest.fixture
def embedding_model_1(openai_provider_fixture):
    """First embedding model for testing embedder swaps."""
    model, _ = EmbeddingModel.objects.get_or_create(
        name="text-embedding-3-small-1",
        defaults={"embedding_provider": openai_provider_fixture},
    )
    return model


@pytest.fixture
def embedding_model_2(openai_provider_fixture):
    """Second embedding model for testing embedder swaps."""
    model, _ = EmbeddingModel.objects.get_or_create(
        name="text-embedding-3-small-2",
        defaults={"embedding_provider": openai_provider_fixture},
    )
    return model


@pytest.fixture
def llm_model_1(openai_provider_fixture):
    """First LLM model for testing llm swaps."""
    model, _ = LLMModel.objects.get_or_create(
        name="gpt-4o-1",
        defaults={"llm_provider": openai_provider_fixture},
    )
    return model


@pytest.fixture
def llm_model_2(openai_provider_fixture):
    """Second LLM model for testing llm swaps."""
    model, _ = LLMModel.objects.get_or_create(
        name="gpt-4o-2",
        defaults={"llm_provider": openai_provider_fixture},
    )
    return model


@pytest.fixture
def embedder_config_1(embedding_model_1, default_org):
    """First embedder config in the default org."""
    config, _ = EmbeddingConfig.objects.get_or_create(
        custom_name="embedder-1",
        defaults={
            "model": embedding_model_1,
            "parameters": {"task_type": "retrieval_document"},
            "org": default_org,
        },
    )
    return config


@pytest.fixture
def embedder_config_2(embedding_model_2, default_org):
    """Second embedder config in the default org."""
    config, _ = EmbeddingConfig.objects.get_or_create(
        custom_name="embedder-2",
        defaults={
            "model": embedding_model_2,
            "parameters": {"task_type": "retrieval_document"},
            "org": default_org,
        },
    )
    return config


@pytest.fixture
def llm_config_1(llm_model_1, default_org):
    """First LLM config in the default org."""
    config, _ = LLMConfig.objects.get_or_create(
        custom_name="llm-config-1",
        defaults={
            "model": llm_model_1,
            "org": default_org,
        },
    )
    return config


@pytest.fixture
def llm_config_2(llm_model_2, default_org):
    """Second LLM config in the default org."""
    config, _ = LLMConfig.objects.get_or_create(
        custom_name="llm-config-2",
        defaults={
            "model": llm_model_2,
            "org": default_org,
        },
    )
    return config


@pytest.fixture
def test_collection(default_org):
    """Create a test source collection."""
    return SourceCollection.objects.create(
        collection_name="Test Collection", org=default_org
    )


@pytest.fixture
def empty_collection(default_org):
    """Create an empty source collection without GraphRag."""
    return SourceCollection.objects.create(
        collection_name="Empty Collection", org=default_org
    )


@pytest.fixture
def existing_graph_rag(test_collection, embedder_config_1, llm_config_1):
    """Create an existing GraphRag for the test collection."""
    base_rag_type = BaseRagType.objects.create(
        source_collection=test_collection,
        rag_type=BaseRagType.RagType.GRAPH,
    )
    return GraphRag.objects.create(
        base_rag_type=base_rag_type,
        embedder=embedder_config_1,
        llm=llm_config_1,
        rag_status=GraphRag.GraphRagStatus.NEW,
    )


@pytest.fixture
def beta_collection(beta, openai_provider_fixture, llm_model_1, embedding_model_1):
    """Create a collection in the beta org (cross-org test)."""
    # Create LLM and embedder configs in the beta org
    beta_embedder = EmbeddingConfig.objects.create(
        custom_name="beta-embedder",
        model=embedding_model_1,
        parameters={"task_type": "retrieval_document"},
        org=beta,
    )
    beta_llm = LLMConfig.objects.create(
        custom_name="beta-llm",
        model=llm_model_1,
        org=beta,
    )
    collection = SourceCollection.objects.create(
        collection_name="Beta Collection", org=beta
    )
    # Create GraphRag in beta org
    base_rag_type = BaseRagType.objects.create(
        source_collection=collection,
        rag_type=BaseRagType.RagType.GRAPH,
    )
    GraphRag.objects.create(
        base_rag_type=base_rag_type,
        embedder=beta_embedder,
        llm=beta_llm,
        rag_status=GraphRag.GraphRagStatus.NEW,
    )
    return collection


@pytest.fixture
def client_create_read_only(db, django_user_model, default_org):
    """Client with CREATE+READ but no UPDATE on Knowledge Sources."""
    return client_with_grants(
        org=default_org,
        django_user_model=django_user_model,
        email="create-read-only@example.com",
        resource_permissions={
            ResourceType.KNOWLEDGE_SOURCES.value: int(
                Permission.CREATE | Permission.READ
            ),
        },
    )


@pytest.fixture
def client_full_crud(db, django_user_model, default_org):
    """Client with FULL_CRUD on Knowledge Sources."""
    return client_with_grants(
        org=default_org,
        django_user_model=django_user_model,
        email="full-crud@example.com",
        resource_permissions={
            ResourceType.KNOWLEDGE_SOURCES.value: FULL_CRUD,
        },
    )


@pytest.fixture
def client_update_read_only(db, django_user_model, default_org):
    """Client with UPDATE+READ but no CREATE on Knowledge Sources."""
    return client_with_grants(
        org=default_org,
        django_user_model=django_user_model,
        email="update-read-only@example.com",
        resource_permissions={
            ResourceType.KNOWLEDGE_SOURCES.value: int(
                Permission.UPDATE | Permission.READ
            ),
        },
    )


# --- Test Cases ---


def _upsert(client, collection, embedder, llm):
    return client.post(
        reverse("graph-rag-collection", args=[collection.collection_id]),
        {"embedder_id": embedder.pk, "llm_id": llm.pk},
        format="json",
    )


@pytest.mark.parametrize(
    "embedder_name, llm_name",
    [("embedder_config_2", "llm_config_1"), ("embedder_config_1", "llm_config_2")],
    ids=["embedder-changed", "llm-changed"],
)
def test_changing_an_existing_graph_rag_without_update_is_403_and_unchanged(
    request, client_create_read_only, existing_graph_rag, test_collection, embedder_name, llm_name
):
    response = _upsert(
        client_create_read_only,
        test_collection,
        request.getfixturevalue(embedder_name),
        request.getfixturevalue(llm_name),
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    existing_graph_rag.refresh_from_db()
    assert (existing_graph_rag.embedder_id, existing_graph_rag.llm_id) == (
        request.getfixturevalue("embedder_config_1").pk,
        request.getfixturevalue("llm_config_1").pk,
    )


def test_create_without_update_creates_the_graph_rag(
    client_create_read_only, empty_collection, embedder_config_1, llm_config_1
):
    response = _upsert(client_create_read_only, empty_collection, embedder_config_1, llm_config_1)

    assert response.status_code == status.HTTP_200_OK
    graph_rag = GraphRag.objects.get(base_rag_type__source_collection=empty_collection)
    assert (graph_rag.embedder_id, graph_rag.llm_id) == (embedder_config_1.pk, llm_config_1.pk)


def test_full_crud_updates_both_fields_of_an_existing_graph_rag(
    client_full_crud, existing_graph_rag, test_collection, embedder_config_2, llm_config_2
):
    response = _upsert(client_full_crud, test_collection, embedder_config_2, llm_config_2)

    assert response.status_code == status.HTTP_200_OK
    existing_graph_rag.refresh_from_db()
    assert (existing_graph_rag.embedder_id, existing_graph_rag.llm_id) == (
        embedder_config_2.pk,
        llm_config_2.pk,
    )


def test_update_without_create_is_403_and_unchanged(
    client_update_read_only, existing_graph_rag, test_collection, embedder_config_2, llm_config_1
):
    original_embedder_id = existing_graph_rag.embedder_id

    response = _upsert(client_update_read_only, test_collection, embedder_config_2, llm_config_1)

    assert response.status_code == status.HTTP_403_FORBIDDEN
    existing_graph_rag.refresh_from_db()
    assert existing_graph_rag.embedder_id == original_embedder_id


def test_another_orgs_collection_is_404_and_unchanged(
    client_create_read_only, beta_collection, embedder_config_1, llm_config_1
):
    foreign_graph_rag = GraphRag.objects.get(base_rag_type__source_collection=beta_collection)
    original_embedder_id = foreign_graph_rag.embedder_id

    response = _upsert(client_create_read_only, beta_collection, embedder_config_1, llm_config_1)

    assert response.status_code == status.HTTP_404_NOT_FOUND
    foreign_graph_rag.refresh_from_db()
    assert foreign_graph_rag.embedder_id == original_embedder_id
