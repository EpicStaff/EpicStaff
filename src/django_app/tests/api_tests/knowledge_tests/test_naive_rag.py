"""The naive-RAG endpoints: one per collection, plus its per-document chunking configs.

Configs are created by POST .../document-configs/initialize/ (and once when the RAG is
created); a GET never creates them. A config id is only ever honoured under the RAG it
belongs to. Cross-org access is covered in test_org_scoping_naive_rag.py.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from ai_models.models import EmbeddingConfig, EmbeddingModel
from tables.models.knowledge_models import (
    BaseRagType,
    DocumentContent,
    DocumentMetadata,
    NaiveRag,
    NaiveRagDocumentConfig,
    SourceCollection,
)
from tests.knowledge_content import stored_document_content

pytestmark = pytest.mark.django_db

MISSING = 99999


@pytest.fixture
def initialized_configs(auth_client, naive_rag, multiple_documents):
    response = auth_client.post(reverse("naive-rag-initialize-configs", args=[naive_rag.naive_rag_id]))
    assert response.status_code == status.HTTP_201_CREATED
    return list(NaiveRagDocumentConfig.objects.filter(naive_rag=naive_rag).order_by("pk"))


@pytest.fixture
def foreign_config(default_org, test_embedding_config):
    """A config of another RAG in the same org: never reachable through ours."""
    collection = SourceCollection.objects.create(collection_name="Another Collection", org=default_org)
    rag = NaiveRag.objects.create(
        base_rag_type=BaseRagType.objects.create(source_collection=collection, rag_type=BaseRagType.RagType.NAIVE),
        embedder=test_embedding_config,
        rag_status=NaiveRag.NaiveRagStatus.NEW,
    )
    document = DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=stored_document_content(b"Another doc content"),
        file_name="another_doc.pdf",
        file_type="pdf",
        file_size=1024,
    )
    return NaiveRagDocumentConfig.objects.get_or_create(
        naive_rag=rag, document=document,
        defaults={"chunk_strategy": "token", "chunk_size": 1000, "chunk_overlap": 150},
    )[0]


def _config_url(naive_rag, config_id):
    return reverse("document-config-detail", args=[naive_rag.naive_rag_id, config_id])


# --- the RAG itself ---------------------------------------------------------


def test_posting_an_embedder_creates_then_switches_the_collections_rag(
    auth_client, source_collection, test_embedding_config, default_org
):
    url = reverse("naive-rag-collection", args=[source_collection.collection_id])

    created = auth_client.post(url, {"embedder_id": test_embedding_config.pk}, format="json")

    assert created.status_code == status.HTTP_200_OK
    assert created.json()["naive_rag"]["embedder"] == test_embedding_config.pk
    rag = NaiveRag.objects.get(base_rag_type__source_collection=source_collection)
    other_embedder = EmbeddingConfig.objects.create(
        custom_name="New Embedder",
        model=EmbeddingModel.objects.create(
            name="text-embedding-ada-002", embedding_provider=test_embedding_config.model.embedding_provider
        ),
        parameters={"task_type": "retrieval_document"},
        org=default_org,
    )

    switched = auth_client.post(url, {"embedder_id": other_embedder.pk}, format="json")

    assert switched.status_code == status.HTTP_200_OK
    rag.refresh_from_db()
    assert rag.embedder == other_embedder
    assert NaiveRag.objects.filter(base_rag_type__source_collection=source_collection).count() == 1


@pytest.mark.parametrize("missing", ["collection", "embedder"])
def test_creating_a_rag_for_something_missing_is_404(auth_client, source_collection, test_embedding_config, missing):
    collection_id = MISSING if missing == "collection" else source_collection.collection_id
    embedder_id = MISSING if missing == "embedder" else test_embedding_config.pk

    response = auth_client.post(
        reverse("naive-rag-collection", args=[collection_id]), {"embedder_id": embedder_id}, format="json"
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert not NaiveRag.objects.exists()


def _chunk_settings(config_filter):
    return sorted(
        NaiveRagDocumentConfig.objects.filter(**config_filter).values_list(
            "document_id", "chunk_strategy", "chunk_size", "chunk_overlap"
        )
    )


@pytest.mark.parametrize(
    ("chunk_body", "expected_settings"),
    [
        ({}, ("token", 1000, 150)),
        ({"chunk_strategy": "character", "chunk_size": 500, "chunk_overlap": 50}, ("character", 500, 50)),
        ({"chunk_size": 1200}, ("token", 1200, 150)),
        ({"chunk_size": 20, "chunk_overlap": 0}, ("token", 20, 0)),
        ({"chunk_size": 8000, "chunk_overlap": 1000}, ("token", 8000, 1000)),
        ({"chunk_overlap": 500}, ("token", 1000, 500)),
        ({"chunk_size": 300}, ("token", 300, 150)),
    ],
    ids=[
        "app-defaults",
        "all-passed",
        "size-only",
        "lowest-limits",
        "highest-limits",
        "overlap-exactly-half-the-default-size",
        "size-exactly-twice-the-default-overlap",
    ],
)
def test_creating_a_rag_gives_every_document_a_config_with_the_passed_chunk_settings(
    auth_client, source_collection, multiple_documents, test_embedding_config, chunk_body, expected_settings
):
    response = auth_client.post(
        reverse("naive-rag-collection", args=[source_collection.collection_id]),
        {"embedder_id": test_embedding_config.pk, **chunk_body},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert _chunk_settings({"naive_rag__base_rag_type__source_collection": source_collection}) == sorted(
        (document.document_id, *expected_settings) for document in multiple_documents
    )


# Each limit row keeps the other field clear of the half-size check, so only the limit can refuse it.
@pytest.mark.parametrize(
    "chunk_body",
    [
        {"chunk_size": 19, "chunk_overlap": 0},
        {"chunk_size": 8001},
        {"chunk_overlap": -1},
        {"chunk_size": 4000, "chunk_overlap": 1001},
        {"chunk_overlap": 501},
        {"chunk_size": 299},
        {"chunk_size": 101, "chunk_overlap": 51},
        {"chunk_strategy": "markdown"},
    ],
    ids=[
        "size-below-minimum",
        "size-above-maximum",
        "overlap-below-minimum",
        "overlap-above-maximum",
        "overlap-just-over-half-the-default-size",
        "size-just-under-twice-the-default-overlap",
        "odd-size-rounds-the-half-down",
        "strategy-not-for-every-file-type",
    ],
)
def test_creating_a_rag_with_invalid_chunk_settings_is_400_and_creates_nothing(
    auth_client, source_collection, multiple_documents, test_embedding_config, chunk_body
):
    response = auth_client.post(
        reverse("naive-rag-collection", args=[source_collection.collection_id]),
        {"embedder_id": test_embedding_config.pk, **chunk_body},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert not NaiveRag.objects.exists()
    assert not NaiveRagDocumentConfig.objects.exists()


def test_switching_the_embedder_ignores_the_chunk_settings(
    auth_client, source_collection, multiple_documents, test_embedding_config, default_org
):
    url = reverse("naive-rag-collection", args=[source_collection.collection_id])
    auth_client.post(url, {"embedder_id": test_embedding_config.pk}, format="json")
    configs_before = _chunk_settings({"naive_rag__base_rag_type__source_collection": source_collection})
    DocumentMetadata.objects.create(
        source_collection=source_collection,
        document_content=DocumentContent.objects.create(content=b"Added later"),
        file_name="added_later.pdf",
        file_type="pdf",
        file_size=1024,
    )
    other_embedder = EmbeddingConfig.objects.create(
        custom_name="Switched Embedder", model=test_embedding_config.model, org=default_org
    )

    response = auth_client.post(
        url,
        {"embedder_id": other_embedder.pk, "chunk_strategy": "character", "chunk_size": 500, "chunk_overlap": 50},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert NaiveRag.objects.get(base_rag_type__source_collection=source_collection).embedder == other_embedder
    assert _chunk_settings({"naive_rag__base_rag_type__source_collection": source_collection}) == configs_before


def test_the_rag_is_read_by_collection_and_by_id(auth_client, source_collection, empty_collection, naive_rag):
    by_collection = auth_client.get(reverse("naive-rag-collection", args=[source_collection.collection_id]))
    detail = auth_client.get(reverse("naive-rag-detail", args=[naive_rag.naive_rag_id]))
    none_yet = auth_client.get(reverse("naive-rag-collection", args=[empty_collection.collection_id]))

    assert by_collection.status_code == detail.status_code == status.HTTP_200_OK
    assert by_collection.json()["naive_rag_id"] == detail.json()["naive_rag_id"] == naive_rag.naive_rag_id
    assert none_yet.status_code == status.HTTP_404_NOT_FOUND


def test_deleting_the_rag_removes_its_base_type(auth_client, naive_rag):
    base_rag_id = naive_rag.base_rag_type.rag_type_id

    response = auth_client.delete(reverse("naive-rag-detail", args=[naive_rag.naive_rag_id]))

    assert response.status_code == status.HTTP_200_OK
    assert not NaiveRag.objects.filter(pk=naive_rag.pk).exists()
    assert not BaseRagType.objects.filter(rag_type_id=base_rag_id).exists()


# --- document configs -------------------------------------------------------


def test_initialize_creates_default_configs_only_for_documents_without_one(
    auth_client, naive_rag, multiple_documents
):
    url = reverse("naive-rag-initialize-configs", args=[naive_rag.naive_rag_id])
    NaiveRagDocumentConfig.objects.create(
        naive_rag=naive_rag, document=multiple_documents[0], chunk_strategy="character", chunk_size=500, chunk_overlap=50
    )

    first = auth_client.post(url)
    again = auth_client.post(url)

    assert first.status_code == status.HTTP_201_CREATED
    assert again.status_code == status.HTTP_200_OK
    configs = {config.document_id: config for config in NaiveRagDocumentConfig.objects.filter(naive_rag=naive_rag)}
    assert set(configs) == {document.document_id for document in multiple_documents}
    assert (configs[multiple_documents[0].document_id].chunk_strategy, configs[multiple_documents[0].document_id].chunk_size) == ("character", 500)
    assert {(c.chunk_strategy, c.chunk_size, c.chunk_overlap) for c in list(configs.values())[1:]} == {("token", 1000, 150)}
    listed = auth_client.get(reverse("document-config-list", args=[naive_rag.naive_rag_id])).json()
    assert listed["total_configs"] == len(listed["configs"]) == 3


# The chunk settings rules are the create endpoint's (one serializer); these pin that initialize applies them.
def test_initialize_gives_new_configs_the_passed_chunk_settings(auth_client, naive_rag, multiple_documents):
    response = auth_client.post(
        reverse("naive-rag-initialize-configs", args=[naive_rag.naive_rag_id]),
        {"chunk_strategy": "character", "chunk_size": 500, "chunk_overlap": 50},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED
    assert _chunk_settings({"naive_rag": naive_rag}) == sorted(
        (document.document_id, "character", 500, 50) for document in multiple_documents
    )


def test_initialize_with_invalid_chunk_settings_is_400_and_creates_nothing(auth_client, naive_rag, multiple_documents):
    response = auth_client.post(
        reverse("naive-rag-initialize-configs", args=[naive_rag.naive_rag_id]),
        {"chunk_size": 100, "chunk_overlap": 51},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert not NaiveRagDocumentConfig.objects.exists()


def test_a_get_never_creates_configs(auth_client, naive_rag, multiple_documents):
    auth_client.get(reverse("naive-rag-detail", args=[naive_rag.naive_rag_id]))
    listed = auth_client.get(reverse("document-config-list", args=[naive_rag.naive_rag_id]))

    assert listed.status_code == status.HTTP_200_OK
    assert listed.json()["total_configs"] == 0


@pytest.mark.parametrize(
    ("body", "expected_status", "expected"),
    [
        ({"chunk_size": 2000, "chunk_overlap": 300, "chunk_strategy": "character", "additional_params": {"custom": "value"}},
         status.HTTP_200_OK, (2000, 300, "character")),
        ({"chunk_size": 1500}, status.HTTP_200_OK, (1500, 150, "token")),
        ({"chunk_size": 10}, status.HTTP_400_BAD_REQUEST, (1000, 150, "token")),
        ({"chunk_size": 100, "chunk_overlap": 150}, status.HTTP_400_BAD_REQUEST, (1000, 150, "token")),
        ({"chunk_size": 1001, "chunk_overlap": 1000}, status.HTTP_400_BAD_REQUEST, (1000, 150, "token")),
        ({"chunk_size": 1000, "chunk_overlap": 501}, status.HTTP_400_BAD_REQUEST, (1000, 150, "token")),
        ({"chunk_size": 1000, "chunk_overlap": 500}, status.HTTP_200_OK, (1000, 500, "token")),
        ({"chunk_size": 200}, status.HTTP_400_BAD_REQUEST, (1000, 150, "token")),
        ({"chunk_strategy": "csv"}, status.HTTP_400_BAD_REQUEST, (1000, 150, "token")),
        ({}, status.HTTP_400_BAD_REQUEST, (1000, 150, "token")),
    ],
    ids=[
        "all-fields",
        "partial",
        "size-below-minimum",
        "overlap-over-size",
        "one-unit-step",
        "overlap-just-over-half",
        "overlap-exactly-half",
        "size-under-twice-the-stored-overlap",
        "strategy-not-allowed-for-the-file-type",
        "nothing-to-update",
    ],
)
def test_updating_a_config(auth_client, naive_rag, naive_rag_document_config, body, expected_status, expected):
    response = auth_client.put(_config_url(naive_rag, naive_rag_document_config.pk), body, format="json")

    assert response.status_code == expected_status
    naive_rag_document_config.refresh_from_db()
    assert (
        naive_rag_document_config.chunk_size,
        naive_rag_document_config.chunk_overlap,
        naive_rag_document_config.chunk_strategy,
    ) == expected


def test_a_config_is_read_and_deleted_by_id(auth_client, naive_rag, naive_rag_document_config):
    url = _config_url(naive_rag, naive_rag_document_config.pk)

    read = auth_client.get(url)
    deleted = auth_client.delete(url)

    assert read.status_code == status.HTTP_200_OK
    assert (read.json()["naive_rag_document_id"], read.json()["chunk_size"]) == (naive_rag_document_config.pk, 1000)
    assert deleted.status_code == status.HTTP_200_OK
    assert deleted.json()["config_id"] == naive_rag_document_config.pk
    assert not NaiveRagDocumentConfig.objects.filter(pk=naive_rag_document_config.pk).exists()


@pytest.mark.parametrize("method", ["get", "put", "delete"])
@pytest.mark.parametrize("target", ["another-rags-config", "missing-config"])
def test_a_config_outside_this_rag_is_404_and_untouched(auth_client, naive_rag, foreign_config, method, target):
    config_id = foreign_config.pk if target == "another-rags-config" else MISSING

    response = getattr(auth_client, method)(_config_url(naive_rag, config_id), {"chunk_size": 3000}, format="json")

    assert response.status_code == status.HTTP_404_NOT_FOUND
    foreign_config.refresh_from_db()
    assert foreign_config.chunk_size == 1000


def _bulk_update(auth_client, naive_rag, items):
    return auth_client.put(reverse("document-config-bulk-update", args=[naive_rag.naive_rag_id]), items, format="json")


def test_bulk_update_changes_only_the_listed_configs(auth_client, naive_rag, initialized_configs):
    listed, untouched = initialized_configs[:2], initialized_configs[2]

    response = _bulk_update(
        auth_client, naive_rag, [{"id": config.pk, "chunk_size": 2500, "chunk_overlap": 400} for config in listed]
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["updated_count"] == 2
    assert {(c.chunk_size, c.chunk_overlap) for c in NaiveRagDocumentConfig.objects.filter(pk__in=[c.pk for c in listed])} == {(2500, 400)}
    untouched.refresh_from_db()
    assert untouched.chunk_size == 1000


def test_bulk_update_applies_valid_items_and_reports_the_invalid_ones_with_207(
    auth_client, naive_rag, initialized_configs
):
    valid, invalid = initialized_configs[:2]

    response = _bulk_update(
        auth_client, naive_rag, [{"id": valid.pk, "chunk_size": 2500}, {"id": invalid.pk, "chunk_size": 100, "chunk_overlap": 150}]
    )

    assert response.status_code == status.HTTP_207_MULTI_STATUS
    assert (response.json()["updated_count"], response.json()["failed_count"]) == (1, 1)
    valid.refresh_from_db()
    invalid.refresh_from_db()
    assert (valid.chunk_size, invalid.chunk_size) == (2500, 1000)


def test_bulk_update_refuses_an_overlap_over_half_the_size(auth_client, naive_rag, initialized_configs):
    config = initialized_configs[0]

    response = _bulk_update(auth_client, naive_rag, [{"id": config.pk, "chunk_size": 1001, "chunk_overlap": 1000}])

    assert response.json()["failed_count"] == 1
    config.refresh_from_db()
    assert (config.chunk_size, config.chunk_overlap) == (1000, 150)


@pytest.mark.parametrize(
    ("items", "expected_status"),
    [
        ([{"id": "own", "chunk_size": 5}], status.HTTP_400_BAD_REQUEST),
        ([{"id": "own"}], status.HTTP_400_BAD_REQUEST),
        ([{"id": "own", "chunk_size": 3000}, {"id": MISSING, "chunk_size": 3000}], status.HTTP_404_NOT_FOUND),
        ([{"id": "foreign", "chunk_size": 3000}], status.HTTP_404_NOT_FOUND),
    ],
    ids=["invalid-size", "nothing-to-update", "unknown-id", "another-rags-config"],
)
def test_a_rejected_bulk_update_changes_nothing(
    auth_client, naive_rag, naive_rag_document_config, foreign_config, items, expected_status
):
    ids = {"own": naive_rag_document_config.pk, "foreign": foreign_config.pk}
    items = [{**item, "id": ids.get(item["id"], item["id"])} for item in items]

    response = _bulk_update(auth_client, naive_rag, items)

    assert response.status_code == expected_status
    for config in (naive_rag_document_config, foreign_config):
        config.refresh_from_db()
        assert config.chunk_size == 1000


def test_bulk_delete_removes_only_this_rags_listed_configs(auth_client, naive_rag, initialized_configs, foreign_config):
    listed = [config.pk for config in initialized_configs[:2]]

    response = auth_client.post(
        reverse("document-config-bulk-delete", args=[naive_rag.naive_rag_id]),
        {"config_ids": [*listed, foreign_config.pk, MISSING]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["deleted_count"] == 2
    assert set(response.json()["deleted_config_ids"]) == set(listed)
    remaining = set(NaiveRagDocumentConfig.objects.values_list("pk", flat=True))
    assert remaining == {initialized_configs[2].pk, foreign_config.pk}


def test_bulk_delete_without_ids_is_400(auth_client, naive_rag):
    response = auth_client.post(
        reverse("document-config-bulk-delete", args=[naive_rag.naive_rag_id]), {"config_ids": []}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST


INVALID_CHUNKER_PARAMS = [
    {"csv": {"rows_in_chunk": 0}},
    {"csv": {"rows_in_chunk": -5}},
    {"character": {"regex": 5}},
    {"csv": None},
]
VALID_CHUNKER_PARAMS = {"csv": {"rows_in_chunk": 50, "headers_level": 2}, "character": {"regex": r"\n\n"}}


@pytest.mark.parametrize("additional_params", INVALID_CHUNKER_PARAMS)
def test_updating_a_config_with_invalid_chunker_params_is_400_and_stores_nothing(
    auth_client, naive_rag, naive_rag_document_config, additional_params
):
    response = auth_client.put(
        _config_url(naive_rag, naive_rag_document_config.pk), {"additional_params": additional_params}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["errors"][0]["field"].startswith("additional_params.")
    naive_rag_document_config.refresh_from_db()
    assert naive_rag_document_config.additional_params == {}


def test_updating_a_config_with_valid_chunker_params_stores_them(auth_client, naive_rag, naive_rag_document_config):
    response = auth_client.put(
        _config_url(naive_rag, naive_rag_document_config.pk), {"additional_params": VALID_CHUNKER_PARAMS}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    naive_rag_document_config.refresh_from_db()
    assert naive_rag_document_config.additional_params == VALID_CHUNKER_PARAMS


def test_bulk_update_reports_a_config_with_invalid_chunker_params_and_applies_the_rest(
    auth_client, naive_rag, initialized_configs
):
    valid, invalid = initialized_configs[:2]

    response = _bulk_update(
        auth_client,
        naive_rag,
        [
            {"id": valid.pk, "additional_params": VALID_CHUNKER_PARAMS},
            {"id": invalid.pk, "additional_params": {"csv": {"rows_in_chunk": 0}}},
        ],
    )

    assert response.status_code == status.HTTP_207_MULTI_STATUS
    assert (response.json()["updated_count"], response.json()["failed_count"]) == (1, 1)
    valid.refresh_from_db()
    invalid.refresh_from_db()
    assert (valid.additional_params, invalid.additional_params) == (VALID_CHUNKER_PARAMS, {})


@pytest.mark.parametrize("additional_params", INVALID_CHUNKER_PARAMS)
def test_chunk_preview_with_invalid_chunker_params_is_400_before_knowledge_is_called(
    auth_client, naive_rag_document_config, additional_params, mocker
):
    knowledge_client = mocker.patch("tables.views.knowledge_views.naive_rag_views.KnowledgeClient")
    response = auth_client.post(
        reverse("process-document-chunking", args=[naive_rag_document_config.naive_rag_id, naive_rag_document_config.pk]),
        {"chunk_strategy": "token", "chunk_size": 1000, "chunk_overlap": 150, "additional_params": additional_params},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["errors"][0]["field"].startswith("additional_params.")
    knowledge_client.assert_not_called()


@pytest.mark.parametrize(
    ("settings", "field"),
    [
        ({"chunk_strategy": "token", "chunk_size": 1001, "chunk_overlap": 1000}, "chunk_overlap"),
        ({"chunk_strategy": "csv", "chunk_size": 1000, "chunk_overlap": 150}, "chunk_strategy"),
    ],
    ids=["one-unit-step", "strategy-not-allowed-for-the-file-type"],
)
def test_chunk_preview_breaking_a_chunking_rule_is_400_before_knowledge_is_called(
    auth_client, naive_rag_document_config, settings, field, mocker
):
    knowledge_client = mocker.patch("tables.views.knowledge_views.naive_rag_views.KnowledgeClient")
    response = auth_client.post(
        reverse("process-document-chunking", args=[naive_rag_document_config.naive_rag_id, naive_rag_document_config.pk]),
        settings,
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert [error["field"] for error in response.json()["errors"]] == [field]
    knowledge_client.assert_not_called()
