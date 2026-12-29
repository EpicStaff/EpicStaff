"""The naive-RAG endpoints: one per collection, plus its per-document chunking configs.

Configs are created by POST .../document-configs/initialize/ (and once when the RAG is
created); a GET never creates them. A config id is only ever honoured under the RAG it
belongs to. Cross-org access is covered in test_org_scoping_naive_rag.py.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from ai_models.models import EmbeddingConfig, EmbeddingModel
from tables.models.knowledge_models import (
    BaseRagType,
    DocumentMetadata,
    NaiveRag,
    NaiveRagChunk,
    NaiveRagDocumentConfig,
    NaiveRagEmbedding,
    SourceCollection,
)
from tests.error_envelope import error_codes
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


def test_creating_the_rag_gives_every_document_a_default_config(
    auth_client, source_collection, multiple_documents, test_embedding_config
):
    url = reverse("naive-rag-collection", args=[source_collection.collection_id])

    response = auth_client.post(url, {"embedder_id": test_embedding_config.pk}, format="json")

    assert response.status_code == status.HTTP_200_OK
    configs = NaiveRagDocumentConfig.objects.filter(
        naive_rag__base_rag_type__source_collection=source_collection
    )
    assert {
        (config.document_id, config.chunk_strategy, config.chunk_size, config.chunk_overlap)
        for config in configs
    } == {(document.document_id, "token", 1000, 150) for document in multiple_documents}


def test_the_rag_is_read_by_collection_and_by_id(auth_client, source_collection, empty_collection, naive_rag):
    by_collection = auth_client.get(reverse("naive-rag-collection", args=[source_collection.collection_id]))
    detail = auth_client.get(reverse("naive-rag-detail", args=[naive_rag.naive_rag_id]))
    none_yet = auth_client.get(reverse("naive-rag-collection", args=[empty_collection.collection_id]))

    assert by_collection.status_code == detail.status_code == status.HTTP_200_OK
    assert by_collection.json()["naive_rag_id"] == detail.json()["naive_rag_id"] == naive_rag.naive_rag_id
    assert none_yet.status_code == status.HTTP_404_NOT_FOUND
    assert error_codes(none_yet.json()) == ["naive_rag_not_found"]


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


def test_a_get_never_creates_configs(auth_client, naive_rag, multiple_documents):
    auth_client.get(reverse("naive-rag-detail", args=[naive_rag.naive_rag_id]))
    listed = auth_client.get(reverse("document-config-list", args=[naive_rag.naive_rag_id]))

    assert listed.status_code == status.HTTP_200_OK
    assert listed.json()["total_configs"] == 0


def test_the_list_counts_each_configs_live_chunks_and_embeddings(
    auth_client, naive_rag, naive_rag_document_config, naive_rag_chunks, multiple_documents
):
    not_indexed = NaiveRagDocumentConfig.objects.create(naive_rag=naive_rag, document=multiple_documents[0])
    for chunk in naive_rag_chunks[:2]:
        NaiveRagEmbedding.objects.create(naive_rag_document_config=naive_rag_document_config, chunk=chunk)
    binned = {"active": False, "soft_deleted_at": timezone.now()}
    binned_chunk = NaiveRagChunk.objects.create(
        naive_rag_document_config=naive_rag_document_config, text="Binned", chunk_index=3, **binned
    )
    NaiveRagEmbedding.objects.create(
        naive_rag_document_config=naive_rag_document_config, chunk=binned_chunk, **binned
    )

    response = auth_client.get(reverse("document-config-list", args=[naive_rag.naive_rag_id]))

    assert response.status_code == status.HTTP_200_OK
    assert {
        config["naive_rag_document_id"]: (config["total_chunks"], config["total_embeddings"])
        for config in response.json()["configs"]
    } == {naive_rag_document_config.pk: (3, 2), not_indexed.pk: (0, 0)}


def test_the_list_reads_any_number_of_configs_in_the_same_number_of_queries(
    auth_client, naive_rag, naive_rag_document_config, multiple_documents
):
    def list_configs() -> tuple[int, int]:
        with CaptureQueriesContext(connection) as queries:
            response = auth_client.get(reverse("document-config-list", args=[naive_rag.naive_rag_id]))
        assert response.status_code == status.HTTP_200_OK
        return len(response.json()["configs"]), len(queries)

    list_configs()  # Fills what the first request caches.

    config_count, query_count_for_one = list_configs()
    assert config_count == 1
    for document in multiple_documents:
        NaiveRagDocumentConfig.objects.create(naive_rag=naive_rag, document=document)

    assert list_configs() == (4, query_count_for_one)


def test_the_list_is_in_file_name_order(auth_client, naive_rag, initialized_configs):
    # The oldest document gets the last name, so neither id gives this order.
    DocumentMetadata.objects.filter(pk=initialized_configs[0].document_id).update(file_name="test_doc_9.pdf")

    response = auth_client.get(reverse("document-config-list", args=[naive_rag.naive_rag_id]))

    assert response.status_code == status.HTTP_200_OK
    assert [config["file_name"] for config in response.json()["configs"]] == [
        "test_doc_1.pdf",
        "test_doc_2.pdf",
        "test_doc_9.pdf",
    ]


@pytest.mark.parametrize(
    ("body", "expected_status", "expected"),
    [
        ({"chunk_size": 2000, "chunk_overlap": 300, "chunk_strategy": "character", "additional_params": {"custom": "value"}},
         status.HTTP_200_OK, (2000, 300, "character")),
        ({"chunk_size": 1500}, status.HTTP_200_OK, (1500, 150, "token")),
        ({"chunk_size": 10}, status.HTTP_400_BAD_REQUEST, (1000, 150, "token")),
        ({"chunk_size": 1000, "chunk_overlap": 501}, status.HTTP_400_BAD_REQUEST, (1000, 150, "token")),
        ({"chunk_size": 1000, "chunk_overlap": 500}, status.HTTP_200_OK, (1000, 500, "token")),
        ({"chunk_size": 200}, status.HTTP_400_BAD_REQUEST, (1000, 150, "token")),
        ({"chunk_strategy": "csv"}, status.HTTP_400_BAD_REQUEST, (1000, 150, "token")),
    ],
    ids=[
        "all-fields",
        "partial",
        "size-below-minimum",
        "overlap-just-over-half",
        "overlap-exactly-half",
        "size-under-twice-the-stored-overlap",
        "strategy-not-allowed-for-the-file-type",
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
def test_another_rags_config_is_404_and_untouched(auth_client, naive_rag, foreign_config, method):
    response = getattr(auth_client, method)(_config_url(naive_rag, foreign_config.pk), {"chunk_size": 3000}, format="json")

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert error_codes(response.json()) == ["document_config_not_found"]
    foreign_config.refresh_from_db()
    assert foreign_config.chunk_size == 1000


def _bulk_update(auth_client, naive_rag, items):
    return auth_client.put(reverse("document-config-bulk-update", args=[naive_rag.naive_rag_id]), items, format="json")


def _config_errors(response, config) -> list[dict]:
    """The `errors` a bulk update reports for `config`."""
    (reported,) = [item for item in response.json()["configs"] if item["naive_rag_document_id"] == config.pk]
    return reported["errors"]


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


@pytest.mark.parametrize(
    ("invalid_change", "rejected_fields"),
    [
        ({"chunk_size": 1001, "chunk_overlap": 1000}, ["chunk_overlap"]),
        ({"additional_params": {"csv": {"rows_in_chunk": 0}}}, ["additional_params.csv.rows_in_chunk"]),
    ],
    ids=["overlap-over-half-the-size", "invalid-chunker-params"],
)
def test_bulk_update_applies_valid_items_and_reports_the_invalid_ones_with_207(
    auth_client, naive_rag, initialized_configs, invalid_change, rejected_fields
):
    valid, invalid = initialized_configs[:2]

    response = _bulk_update(auth_client, naive_rag, [{"id": valid.pk, "chunk_size": 2500}, {"id": invalid.pk, **invalid_change}])

    assert response.status_code == status.HTTP_207_MULTI_STATUS
    assert (response.json()["updated_count"], response.json()["failed_count"]) == (1, 1)
    assert [error["field"] for error in _config_errors(response, invalid)] == rejected_fields
    assert _config_errors(response, valid) == []
    valid.refresh_from_db()
    invalid.refresh_from_db()
    assert valid.chunk_size == 2500
    assert (invalid.chunk_size, invalid.chunk_overlap, invalid.additional_params) == (1000, 150, {})


@pytest.mark.parametrize(
    ("items", "expected_status"),
    [
        ([{"id": "own", "chunk_size": 5}], status.HTTP_400_BAD_REQUEST),
        ([{"id": "own", "chunk_size": 3000}, {"id": MISSING, "chunk_size": 3000}], status.HTTP_400_BAD_REQUEST),
        ([{"id": "foreign", "chunk_size": 3000}], status.HTTP_400_BAD_REQUEST),
    ],
    ids=["invalid-size", "unknown-id", "another-rags-config"],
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


INVALID_CHUNKER_PARAMS = [
    {"csv": {"rows_in_chunk": 0}},
    {"character": {"regex": 5}},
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
    assert response.json()["errors"][0]["attr"].startswith("additional_params.")
    naive_rag_document_config.refresh_from_db()
    assert naive_rag_document_config.additional_params == {}


def test_updating_a_config_with_valid_chunker_params_stores_them(auth_client, naive_rag, naive_rag_document_config):
    response = auth_client.put(
        _config_url(naive_rag, naive_rag_document_config.pk), {"additional_params": VALID_CHUNKER_PARAMS}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    naive_rag_document_config.refresh_from_db()
    assert naive_rag_document_config.additional_params == VALID_CHUNKER_PARAMS


@pytest.mark.parametrize(
    ("settings", "field_prefix"),
    [
        ({"chunk_strategy": "token", "chunk_size": 1001, "chunk_overlap": 1000}, "chunk_overlap"),
        ({"chunk_strategy": "csv", "chunk_size": 1000, "chunk_overlap": 150}, "chunk_strategy"),
        (
            {"chunk_strategy": "token", "chunk_size": 1000, "chunk_overlap": 150,
             "additional_params": {"csv": {"rows_in_chunk": 0}}},
            "additional_params.",
        ),
    ],
    ids=["overlap-over-half-the-size", "strategy-not-allowed-for-the-file-type", "invalid-chunker-params"],
)
def test_chunk_preview_breaking_a_chunking_rule_is_400_before_knowledge_is_called(
    auth_client, naive_rag_document_config, settings, field_prefix, mocker
):
    knowledge_client = mocker.patch("tables.views.knowledge_views.naive_rag_views.KnowledgeClient")
    response = auth_client.post(
        reverse("process-document-chunking", args=[naive_rag_document_config.naive_rag_id, naive_rag_document_config.pk]),
        settings,
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["errors"][0]["attr"].startswith(field_prefix)
    knowledge_client.assert_not_called()
