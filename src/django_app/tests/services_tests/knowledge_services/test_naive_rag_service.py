"""
Integration tests for NaiveRagService and NaiveRag.update_rag_status.
Real DB, no mocking — these services touch neither Redis nor LLM APIs.
"""

import pytest
from rest_framework.exceptions import ValidationError

from tables.models.knowledge_models import (
    DocumentMetadata,
    BaseRagType,
    NaiveRag,
    NaiveRagDocumentConfig,
)
from tables.services.knowledge_services.naive_rag_service import NaiveRagService
from tables.exceptions import (
    EmbeddingIndexingInProgressException,
    InvalidChunkParametersException,
)

from .conftest import make_naive_rag_config
from tests.knowledge_content import stored_document_content

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_doc(collection, suffix=""):
    content = stored_document_content(b"x")
    return DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=content,
        file_name=f"doc{suffix}.pdf",
        file_type="pdf",
        file_size=512,
    )


S = NaiveRagDocumentConfig.NaiveRagDocumentStatus


# ---------------------------------------------------------------------------
# 1. NaiveRag.update_rag_status matrix
# ---------------------------------------------------------------------------


R = NaiveRag.NaiveRagStatus


@pytest.mark.parametrize(
    ("statuses", "outdated_reason", "expected"),
    [
        ([S.COMPLETED], False, R.COMPLETED),
        ([S.FAILED], False, R.FAILED),
        ([S.COMPLETED, S.FAILED], False, R.PARTIAL),
        ([S.OUTDATED, S.COMPLETED], False, R.OUTDATED),
        ([S.PROCESSING], False, R.PROCESSING),
        # A rag that lost all its configs goes back to new, whatever it was.
        ([], False, R.NEW),
        ([S.COMPLETED], True, R.OUTDATED),
    ],
    ids=[
        "completed", "failed", "completed-and-failed-is-partial", "any-outdated",
        "any-processing", "no-configs", "outdated-reason-forces-outdated",
    ],
)
def test_rag_status_follows_its_document_configs(
    source_collection, test_embedding_config, statuses, outdated_reason, expected
):
    base = BaseRagType.objects.create(
        source_collection=source_collection, rag_type=BaseRagType.RagType.NAIVE
    )
    rag = NaiveRag.objects.create(
        base_rag_type=base,
        embedder=test_embedding_config,
        rag_status=R.NEW if statuses else R.COMPLETED,
    )
    for index, status in enumerate(statuses):
        make_naive_rag_config(rag, _make_doc(source_collection, suffix=f"_status_{index}"), status)
    if outdated_reason:
        rag.add_outdated_reason("changed_embedding_config", "Embedding config changed.")

    rag.update_rag_status()

    assert rag.rag_status == expected


# ---------------------------------------------------------------------------
# 2. create_or_update_naive_rag
# ---------------------------------------------------------------------------


# An embedder swap outdates the RAG whenever the new config produces other vectors.
EMBEDDERS_WITH_OTHER_VECTORS = pytest.mark.parametrize(
    "new_embedder_fixture",
    [
        "other_provider_embedding_config",
        "same_provider_other_model_embedding_config",
        "other_dimensions_embedding_config",
    ],
    ids=["other-provider", "same-provider-other-model", "same-model-other-dimensions"],
)


class TestCreateOrUpdateNaiveRag:
    @EMBEDDERS_WITH_OTHER_VECTORS
    def test_swap_to_an_embedder_with_other_vectors_outdates_rag_and_configs(
        self, request, empty_collection, test_embedding_config, new_embedder_fixture
    ):
        new_embedder = request.getfixturevalue(new_embedder_fixture)
        rag = NaiveRagService.create_or_update_naive_rag(
            collection_id=empty_collection.collection_id,
            embedder_id=test_embedding_config.pk,
        )
        doc = _make_doc(empty_collection, "_upd1")
        config = make_naive_rag_config(rag, doc, S.COMPLETED)

        updated_rag = NaiveRagService.create_or_update_naive_rag(
            collection_id=empty_collection.collection_id,
            embedder_id=new_embedder.pk,
        )

        updated_rag.refresh_from_db()
        assert updated_rag.embedder_id == new_embedder.pk
        assert updated_rag.rag_status == NaiveRag.NaiveRagStatus.OUTDATED
        assert "changed_embedding_config" in updated_rag.outdated_reasons

        config.refresh_from_db()
        assert config.status == S.OUTDATED

    def test_update_with_same_provider_different_embedder_does_not_outdate(
        self, empty_collection, test_embedding_config, same_provider_embedding_config
    ):
        rag = NaiveRagService.create_or_update_naive_rag(
            collection_id=empty_collection.collection_id,
            embedder_id=test_embedding_config.pk,
        )
        doc = _make_doc(empty_collection, "_upd2")
        config = make_naive_rag_config(rag, doc, S.COMPLETED)

        # Update with SAME-provider but different embedder pk
        updated_rag = NaiveRagService.create_or_update_naive_rag(
            collection_id=empty_collection.collection_id,
            embedder_id=same_provider_embedding_config.pk,
        )
        updated_rag.refresh_from_db()
        # Embedder is swapped
        assert updated_rag.embedder_id == same_provider_embedding_config.pk
        # Same model and dimensions, only task_type differs: the vectors stay valid
        assert updated_rag.rag_status != NaiveRag.NaiveRagStatus.OUTDATED
        config.refresh_from_db()
        assert config.status == S.COMPLETED

    @pytest.mark.parametrize(
        ("document_status", "rag_status"),
        [(S.NEW, R.NEW), (S.FAILED, R.FAILED)],
        ids=["never-indexed", "every-document-failed"],
    )
    def test_swap_of_a_rag_holding_no_vectors_changes_only_the_embedder(
        self,
        empty_collection,
        test_embedding_config,
        other_provider_embedding_config,
        document_status,
        rag_status,
    ):
        rag = NaiveRagService.create_or_update_naive_rag(
            collection_id=empty_collection.collection_id,
            embedder_id=test_embedding_config.pk,
        )
        config = make_naive_rag_config(rag, _make_doc(empty_collection, "_empty"), document_status)
        rag.rag_status = rag_status
        rag.save(update_fields=["rag_status"])

        NaiveRagService.create_or_update_naive_rag(
            collection_id=empty_collection.collection_id,
            embedder_id=other_provider_embedding_config.pk,
        )

        rag.refresh_from_db()
        config.refresh_from_db()
        assert (rag.embedder_id, rag.rag_status, rag.outdated_reasons, config.status) == (
            other_provider_embedding_config.pk,
            rag_status,
            {},
            document_status,
        )

    def test_swap_to_other_vectors_is_refused_while_the_rag_is_indexing(
        self, empty_collection, test_embedding_config, other_provider_embedding_config
    ):
        rag = NaiveRagService.create_or_update_naive_rag(
            collection_id=empty_collection.collection_id,
            embedder_id=test_embedding_config.pk,
        )
        config = make_naive_rag_config(rag, _make_doc(empty_collection, "_busy"), S.COMPLETED)
        rag.rag_status = R.PROCESSING
        rag.indexing_document_config_ids = [config.naive_rag_document_id]
        rag.save(update_fields=["rag_status", "indexing_document_config_ids"])

        with pytest.raises(EmbeddingIndexingInProgressException) as refusal:
            NaiveRagService.create_or_update_naive_rag(
                collection_id=empty_collection.collection_id,
                embedder_id=other_provider_embedding_config.pk,
            )

        assert refusal.value.default_code == "embedding_indexing_in_progress"
        rag.refresh_from_db()
        config.refresh_from_db()
        assert (rag.embedder_id, rag.rag_status, rag.outdated_reasons, config.status) == (
            test_embedding_config.pk,
            R.PROCESSING,
            {},
            S.COMPLETED,
        )

    def test_swap_to_the_same_vectors_succeeds_while_the_rag_is_indexing(
        self, empty_collection, test_embedding_config, same_provider_embedding_config
    ):
        rag = NaiveRagService.create_or_update_naive_rag(
            collection_id=empty_collection.collection_id,
            embedder_id=test_embedding_config.pk,
        )
        config = make_naive_rag_config(rag, _make_doc(empty_collection, "_busy"), S.COMPLETED)
        rag.rag_status = R.PROCESSING
        rag.indexing_document_config_ids = [config.naive_rag_document_id]
        rag.save(update_fields=["rag_status", "indexing_document_config_ids"])

        NaiveRagService.create_or_update_naive_rag(
            collection_id=empty_collection.collection_id,
            embedder_id=same_provider_embedding_config.pk,
        )

        rag.refresh_from_db()
        config.refresh_from_db()
        assert (rag.embedder_id, rag.rag_status, rag.outdated_reasons, config.status) == (
            same_provider_embedding_config.pk,
            R.PROCESSING,
            {},
            S.COMPLETED,
        )


# ---------------------------------------------------------------------------
# 3. update_document_config
# ---------------------------------------------------------------------------


class TestUpdateDocumentConfig:
    def test_editing_completed_config_marks_outdated(self, naive_rag, document_metadata):
        config = make_naive_rag_config(naive_rag, document_metadata, S.COMPLETED)
        naive_rag.rag_status = NaiveRag.NaiveRagStatus.COMPLETED
        naive_rag.save(update_fields=["rag_status"])

        NaiveRagService.update_document_config(
            config_id=config.naive_rag_document_id,
            naive_rag_id=naive_rag.naive_rag_id,
            data={"chunk_size": 800},
        )

        config.refresh_from_db()
        naive_rag.refresh_from_db()
        assert config.status == S.OUTDATED
        assert naive_rag.rag_status == NaiveRag.NaiveRagStatus.OUTDATED

    def test_a_stored_config_past_the_limits_must_be_fixed_by_the_next_edit(
        self, naive_rag, document_metadata
    ):
        # Stored by an earlier import that skipped the limits; the merged settings are
        # what the next indexing run would use, so an edit leaving them is refused.
        config = make_naive_rag_config(naive_rag, document_metadata, S.NEW)
        NaiveRagDocumentConfig.objects.filter(pk=config.pk).update(
            chunk_size=500_000, chunk_overlap=499_999
        )

        with pytest.raises(InvalidChunkParametersException):
            NaiveRagService.update_document_config(
                config_id=config.naive_rag_document_id,
                naive_rag_id=naive_rag.naive_rag_id,
                data={"chunk_strategy": "character"},
            )
        NaiveRagService.update_document_config(
            config_id=config.naive_rag_document_id,
            naive_rag_id=naive_rag.naive_rag_id,
            data={"chunk_size": 1000, "chunk_overlap": 150},
        )

        config.refresh_from_db()
        assert (config.chunk_size, config.chunk_overlap) == (1000, 150)

    def test_no_op_update_does_not_change_status(self, naive_rag, document_metadata):
        config = make_naive_rag_config(naive_rag, document_metadata, S.COMPLETED)

        NaiveRagService.update_document_config(
            config_id=config.naive_rag_document_id,
            naive_rag_id=naive_rag.naive_rag_id,
            data={"chunk_size": config.chunk_size},  # same value
        )

        config.refresh_from_db()
        assert config.status == S.COMPLETED


class TestValidateAdditionalParams:
    @pytest.mark.parametrize(
        "additional_params",
        [
            {},
            {"csv": {"rows_in_chunk": 10000, "headers_level": 0}},
            {"character": {"regex": None}},
            {"character": {"regex": "a" * 256}},
            {"csv": {"rows_in_chunk": 5}, "character": {"regex": ","}, "markdown": {"x": 1}},
        ],
    )
    def test_valid_params_are_accepted(self, additional_params):
        NaiveRagService.validate_additional_params(additional_params)

    @pytest.mark.parametrize(
        ("additional_params", "field"),
        [
            ({"csv": {"rows_in_chunk": 0}}, "additional_params.csv.rows_in_chunk"),
            ({"csv": {"rows_in_chunk": 10001}}, "additional_params.csv.rows_in_chunk"),
            ({"csv": {"rows_in_chunk": True}}, "additional_params.csv.rows_in_chunk"),
            ({"csv": {"rows_in_chunk": "10"}}, "additional_params.csv.rows_in_chunk"),
            ({"csv": {"headers_level": -1}}, "additional_params.csv.headers_level"),
            ({"csv": {"headers_level": 101}}, "additional_params.csv.headers_level"),
            ({"csv": 5}, "additional_params.csv"),
            ({"character": None}, "additional_params.character"),
            ({"character": {"regex": 5}}, "additional_params.character.regex"),
            ({"character": {"regex": "a" * 257}}, "additional_params.character.regex"),
            ([1, 2], "additional_params"),
        ],
    )
    def test_invalid_params_are_rejected_naming_the_field(self, additional_params, field):
        with pytest.raises(InvalidChunkParametersException) as raised:
            NaiveRagService.validate_additional_params(additional_params)

        assert list(raised.value.detail) == [field]

    def test_every_invalid_parameter_is_reported(self):
        with pytest.raises(InvalidChunkParametersException) as raised:
            NaiveRagService.validate_additional_params(
                {"csv": {"rows_in_chunk": 0, "headers_level": -1}, "character": {"regex": 1}}
            )

        assert list(raised.value.detail) == [
            "additional_params.csv.rows_in_chunk",
            "additional_params.csv.headers_level",
            "additional_params.character.regex",
        ]


# ---------------------------------------------------------------------------
# 4. bulk_update_document_configs_with_partial_errors
# ---------------------------------------------------------------------------


class TestBulkUpdateDocumentConfigs:
    def test_updating_completed_configs_flips_to_outdated(
        self, naive_rag, source_collection
    ):
        doc = _make_doc(source_collection, "_bc")
        cfg = make_naive_rag_config(naive_rag, doc, S.COMPLETED)
        naive_rag.rag_status = NaiveRag.NaiveRagStatus.COMPLETED
        naive_rag.save(update_fields=["rag_status"])

        NaiveRagService.bulk_update_document_configs_with_partial_errors(
            naive_rag_id=naive_rag.naive_rag_id,
            data=[{"id": cfg.naive_rag_document_id, "chunk_size": 750}],
        )

        cfg.refresh_from_db()
        naive_rag.refresh_from_db()
        assert cfg.status == S.OUTDATED
        assert naive_rag.rag_status == NaiveRag.NaiveRagStatus.OUTDATED


# ---------------------------------------------------------------------------
# 5. bulk_delete_document_configs
# ---------------------------------------------------------------------------


class TestBulkDeleteDocumentConfigs:
    def test_delete_failed_leaves_rag_completed(self, naive_rag, source_collection):
        doc_a = _make_doc(source_collection, "_bd_a")
        doc_b = _make_doc(source_collection, "_bd_b")
        make_naive_rag_config(naive_rag, doc_a, S.COMPLETED)
        cfg_b = make_naive_rag_config(naive_rag, doc_b, S.FAILED)
        naive_rag.rag_status = NaiveRag.NaiveRagStatus.PARTIAL
        naive_rag.save(update_fields=["rag_status"])

        NaiveRagService.bulk_delete_document_configs(
            naive_rag_id=naive_rag.naive_rag_id,
            config_ids=[cfg_b.naive_rag_document_id],
        )

        naive_rag.refresh_from_db()
        assert naive_rag.rag_status == NaiveRag.NaiveRagStatus.COMPLETED

    def test_delete_outdated_config_clears_outdated_reasons(
        self, naive_rag, source_collection
    ):
        """Deleting the only OUTDATED config clears rag-level outdated_reasons."""
        doc_outdated = _make_doc(source_collection, "_bd_out")
        doc_completed = _make_doc(source_collection, "_bd_comp")
        cfg_outdated = make_naive_rag_config(naive_rag, doc_outdated, S.OUTDATED)
        make_naive_rag_config(naive_rag, doc_completed, S.COMPLETED)

        naive_rag.add_outdated_reason("document_config_changed", "Changed.")
        naive_rag.rag_status = NaiveRag.NaiveRagStatus.OUTDATED
        naive_rag.save(update_fields=["rag_status", "outdated_reasons"])

        NaiveRagService.bulk_delete_document_configs(
            naive_rag_id=naive_rag.naive_rag_id,
            config_ids=[cfg_outdated.naive_rag_document_id],
        )

        naive_rag.refresh_from_db()
        assert naive_rag.rag_status == NaiveRag.NaiveRagStatus.COMPLETED
        assert naive_rag.outdated_reasons == {}
