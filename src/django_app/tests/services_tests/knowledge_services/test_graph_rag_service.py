"""
Integration tests for GraphRagService and GraphRag.update_rag_status.
Real DB, no mocking — these services touch neither Redis nor LLM APIs.
"""

import pytest
from rest_framework.exceptions import ValidationError

from tables.models.knowledge_models import (
    DocumentMetadata,
    BaseRagType,
    GraphRag,
    GraphRagDocument,
    GraphRagIndexConfig,
)
from tables.services.knowledge_services.graph_rag_service import GraphRagService
from tables.exceptions import (
    EmbeddingIndexingInProgressException,
    InvalidChunkParametersException,
    GraphRagDocumentNotFoundException,
)

from .conftest import make_graph_rag_document
from tests.knowledge_content import stored_document_content

pytestmark = pytest.mark.django_db

S = GraphRagDocument.Status


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_doc(collection, suffix=""):
    content = stored_document_content(b"graph doc")
    return DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=content,
        file_name=f"graph_doc{suffix}.pdf",
        file_type="pdf",
        file_size=256,
    )


# ---------------------------------------------------------------------------
# 1. GraphRag.update_rag_status matrix
# ---------------------------------------------------------------------------


class TestGraphRagUpdateStatus:
    def _fresh_rag(self, source_collection, test_embedding_config, llm_config):
        """Empty GraphRag (no linked documents)."""
        from tables.constants.knowledge_constants import (
            GRAPHRAG_DEFAULT_INPUT_FILE_TYPE,
            GRAPHRAG_DEFAULT_CHUNK_SIZE,
            GRAPHRAG_DEFAULT_CHUNK_OVERLAP,
            GRAPHRAG_DEFAULT_CHUNK_STRATEGY,
            GRAPHRAG_DEFAULT_ENTITY_TYPES,
            GRAPHRAG_DEFAULT_MAX_GLEANINGS,
            GRAPHRAG_DEFAULT_MAX_CLUSTER_SIZE,
        )

        index_config = GraphRagIndexConfig.objects.create(
            file_type=GRAPHRAG_DEFAULT_INPUT_FILE_TYPE,
            chunk_size=GRAPHRAG_DEFAULT_CHUNK_SIZE,
            chunk_overlap=GRAPHRAG_DEFAULT_CHUNK_OVERLAP,
            chunk_strategy=GRAPHRAG_DEFAULT_CHUNK_STRATEGY,
            entity_types=GRAPHRAG_DEFAULT_ENTITY_TYPES.copy(),
            max_gleanings=GRAPHRAG_DEFAULT_MAX_GLEANINGS,
            max_cluster_size=GRAPHRAG_DEFAULT_MAX_CLUSTER_SIZE,
        )
        base = BaseRagType.objects.create(
            source_collection=source_collection, rag_type=BaseRagType.RagType.GRAPH
        )
        return GraphRag.objects.create(
            base_rag_type=base,
            embedder=test_embedding_config,
            llm=llm_config,
            index_config=index_config,
        )

    @pytest.mark.parametrize(
        ("statuses", "setup", "expected"),
        [
            ([S.COMPLETED], None, "completed"),
            ([S.FAILED], None, "failed"),
            # GraphRag has no PARTIAL status: completed + failed is completed.
            ([S.COMPLETED, S.FAILED], None, "completed"),
            # A rag that lost all its documents goes back to new, whatever it was.
            ([], "was-completed", "new"),
            ([S.NEW], "indexing", "processing"),
            ([S.COMPLETED], "outdated-reason", "outdated"),
        ],
        ids=[
            "completed", "failed", "completed-and-failed", "no-documents",
            "indexing", "outdated-reason-forces-outdated",
        ],
    )
    def test_rag_status_follows_its_documents(
        self, source_collection, test_embedding_config, llm_config, statuses, setup, expected
    ):
        rag = self._fresh_rag(source_collection, test_embedding_config, llm_config)
        links = [
            make_graph_rag_document(rag, _make_doc(source_collection, f"_g{index}"), status)
            for index, status in enumerate(statuses)
        ]
        if setup == "was-completed":
            rag.rag_status = GraphRag.GraphRagStatus.COMPLETED
        elif setup == "indexing":
            rag.indexing_document_config_ids = [links[0].graph_rag_document_id]
            rag.save(update_fields=["indexing_document_config_ids"])
        elif setup == "outdated-reason":
            rag.add_outdated_reason("index_config_changed", "Config changed.")

        rag.update_rag_status()

        assert rag.rag_status == GraphRag.GraphRagStatus(expected)


# ---------------------------------------------------------------------------
# 2. create_or_update_graph_rag
# ---------------------------------------------------------------------------


class TestCreateOrUpdateGraphRag:
    def test_create_makes_documents_and_index_config(
        self, source_collection, multiple_documents, test_embedding_config, llm_config
    ):
        # multiple_documents fixture creates 3 docs in source_collection
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        assert rag.graph_rag_id is not None
        assert rag.index_config is not None
        linked_count = rag.graph_rag_documents.count()
        assert linked_count == len(multiple_documents)
        statuses = set(rag.graph_rag_documents.values_list("status", flat=True))
        assert statuses == {S.NEW}

    @pytest.mark.parametrize(
        "new_embedder_fixture",
        [
            "other_provider_embedding_config",
            "same_provider_other_model_embedding_config",
            "other_dimensions_embedding_config",
        ],
        ids=["other-provider", "same-provider-other-model", "same-model-other-dimensions"],
    )
    def test_swap_to_an_embedder_with_other_vectors_outdates_rag_and_completed_docs(
        self,
        request,
        source_collection,
        multiple_documents,
        test_embedding_config,
        llm_config,
        new_embedder_fixture,
    ):
        new_embedder = request.getfixturevalue(new_embedder_fixture)
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        rag.graph_rag_documents.update(status=S.COMPLETED)

        updated_rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=new_embedder.pk,
            llm_id=llm_config.pk,
        )

        updated_rag.refresh_from_db()
        assert updated_rag.embedder_id == new_embedder.pk
        assert updated_rag.rag_status == GraphRag.GraphRagStatus.OUTDATED
        assert "changed_embedding_config" in updated_rag.outdated_reasons
        assert set(updated_rag.graph_rag_documents.values_list("status", flat=True)) == {
            S.OUTDATED
        }

    def test_swap_to_an_embedder_with_the_same_vectors_keeps_rag_and_docs(
        self,
        source_collection,
        multiple_documents,
        test_embedding_config,
        same_provider_embedding_config,
        llm_config,
    ):
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        rag.graph_rag_documents.update(status=S.COMPLETED)
        rag.rag_status = GraphRag.GraphRagStatus.COMPLETED
        rag.save(update_fields=["rag_status"])

        # Same model and dimensions, only task_type differs: the vectors stay valid.
        updated_rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=same_provider_embedding_config.pk,
            llm_id=llm_config.pk,
        )

        updated_rag.refresh_from_db()
        assert updated_rag.embedder_id == same_provider_embedding_config.pk
        assert updated_rag.rag_status == GraphRag.GraphRagStatus.COMPLETED
        assert updated_rag.outdated_reasons == {}
        assert set(updated_rag.graph_rag_documents.values_list("status", flat=True)) == {
            S.COMPLETED
        }

    def _indexing_rag(self, source_collection, test_embedding_config, llm_config):
        """A RAG whose documents are completed and one of them is being indexed again."""
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        rag.graph_rag_documents.update(status=S.COMPLETED)
        being_indexed = rag.graph_rag_documents.order_by("graph_rag_document_id").first()
        rag.rag_status = GraphRag.GraphRagStatus.PROCESSING
        rag.indexing_document_config_ids = [being_indexed.graph_rag_document_id]
        rag.save(update_fields=["rag_status", "indexing_document_config_ids"])
        return rag

    @staticmethod
    def _stored(rag):
        rag.refresh_from_db()
        return (
            rag.embedder_id,
            rag.rag_status,
            rag.outdated_reasons,
            set(rag.graph_rag_documents.values_list("status", flat=True)),
        )

    def test_swap_to_other_vectors_is_refused_while_the_rag_is_indexing(
        self,
        source_collection,
        multiple_documents,
        test_embedding_config,
        same_provider_other_model_embedding_config,
        llm_config,
    ):
        rag = self._indexing_rag(source_collection, test_embedding_config, llm_config)

        with pytest.raises(EmbeddingIndexingInProgressException) as refusal:
            GraphRagService.create_or_update_graph_rag(
                collection_id=source_collection.collection_id,
                embedder_id=same_provider_other_model_embedding_config.pk,
                llm_id=llm_config.pk,
            )

        assert refusal.value.default_code == "embedding_indexing_in_progress"
        assert self._stored(rag) == (
            test_embedding_config.pk,
            GraphRag.GraphRagStatus.PROCESSING,
            {},
            {S.COMPLETED},
        )

    def test_swap_to_the_same_vectors_succeeds_while_the_rag_is_indexing(
        self,
        source_collection,
        multiple_documents,
        test_embedding_config,
        same_provider_embedding_config,
        llm_config,
    ):
        rag = self._indexing_rag(source_collection, test_embedding_config, llm_config)

        GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=same_provider_embedding_config.pk,
            llm_id=llm_config.pk,
        )

        assert self._stored(rag) == (
            same_provider_embedding_config.pk,
            GraphRag.GraphRagStatus.PROCESSING,
            {},
            {S.COMPLETED},
        )

    @pytest.mark.parametrize(
        ("document_status", "rag_status"),
        [(S.NEW, GraphRag.GraphRagStatus.NEW), (S.FAILED, GraphRag.GraphRagStatus.FAILED)],
        ids=["never-indexed", "every-document-failed"],
    )
    def test_swap_of_a_rag_holding_no_vectors_changes_only_the_embedder(
        self,
        source_collection,
        multiple_documents,
        test_embedding_config,
        other_provider_embedding_config,
        llm_config,
        document_status,
        rag_status,
    ):
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        rag.graph_rag_documents.update(status=document_status)
        rag.rag_status = rag_status
        rag.save(update_fields=["rag_status"])

        GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=other_provider_embedding_config.pk,
            llm_id=llm_config.pk,
        )

        assert self._stored(rag) == (
            other_provider_embedding_config.pk,
            rag_status,
            {},
            {document_status},
        )


# ---------------------------------------------------------------------------
# 3. remove_documents_from_graph_rag
# ---------------------------------------------------------------------------


class TestRemoveDocumentsFromGraphRag:
    def test_remove_completed_doc_outdates_remaining_and_returns_document_ids(
        self, source_collection, test_embedding_config, llm_config
    ):
        # Create docs BEFORE creating the GraphRag so they are auto-linked on creation.
        doc_a = _make_doc(source_collection, "_ra")
        doc_b = _make_doc(source_collection, "_rb")
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        rag.graph_rag_documents.update(status=S.COMPLETED)

        result = GraphRagService.remove_documents_from_graph_rag(
            graph_rag_id=rag.graph_rag_id,
            document_ids=[doc_a.document_id],
        )

        rag.refresh_from_db()
        assert rag.rag_status == GraphRag.GraphRagStatus.OUTDATED
        assert result["removed_document_ids"] == [doc_a.document_id]
        remaining = rag.graph_rag_documents.get(document_id=doc_b.document_id)
        assert remaining.status == S.OUTDATED

    def test_removing_the_only_unindexed_doc_leaves_rag_new(
        self, source_collection, test_embedding_config, llm_config
    ):
        # Create doc BEFORE creating the GraphRag so it is auto-linked.
        doc = _make_doc(source_collection, "_rall")
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        # status stays NEW (default)

        GraphRagService.remove_documents_from_graph_rag(
            graph_rag_id=rag.graph_rag_id,
            document_ids=[doc.document_id],
        )

        rag.refresh_from_db()
        assert rag.rag_status == GraphRag.GraphRagStatus.NEW

    def test_not_linked_document_id_raises(
        self, source_collection, test_embedding_config, llm_config
    ):
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        with pytest.raises(ValidationError) as refused:
            GraphRagService.remove_documents_from_graph_rag(
                graph_rag_id=rag.graph_rag_id,
                document_ids=[999999],
            )

        # The ids came in the body: a 400 naming the field, not a 404.
        assert refused.value.get_codes() == {"document_ids": ["graph_rag_document_not_found"]}


# ---------------------------------------------------------------------------
# 4. delete_document (single)
# ---------------------------------------------------------------------------


class TestDeleteDocumentGraphRag:
    def test_removing_one_of_two_completed_docs_outdates_rag(
        self, source_collection, test_embedding_config, llm_config
    ):
        """Removing one COMPLETED doc when another COMPLETED doc remains → OUTDATED."""
        # Create both docs BEFORE graphrag so they are auto-linked.
        doc_a = _make_doc(source_collection, "_dd_ca")
        doc_b = _make_doc(source_collection, "_dd_cb")
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        rag.graph_rag_documents.update(status=S.COMPLETED)
        rag.rag_status = GraphRag.GraphRagStatus.COMPLETED
        rag.save(update_fields=["rag_status"])

        # Remove only doc_a; doc_b remains.
        GraphRagService.delete_document(
            graph_rag_id=rag.graph_rag_id, document_id=doc_a.document_id
        )

        rag.refresh_from_db()
        assert rag.rag_status == GraphRag.GraphRagStatus.OUTDATED
        # Remaining doc_b should also be flipped to OUTDATED.
        remaining = rag.graph_rag_documents.get(document_id=doc_b.document_id)
        assert remaining.status == S.OUTDATED

    def test_removing_last_indexed_doc_gives_new(
        self, source_collection, test_embedding_config, llm_config
    ):
        """
        Removing the only COMPLETED doc with no remaining indexed docs.
        The sync marks remaining COMPLETED→OUTDATED (none), finds no outdated docs,
        and recomputes to NEW. This is correct: no content left to be stale.
        """
        # Create doc BEFORE graphrag so it is auto-linked.
        doc = _make_doc(source_collection, "_dd_last")
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        rag.graph_rag_documents.update(status=S.COMPLETED)
        rag.rag_status = GraphRag.GraphRagStatus.COMPLETED
        rag.save(update_fields=["rag_status"])

        GraphRagService.delete_document(
            graph_rag_id=rag.graph_rag_id, document_id=doc.document_id
        )

        rag.refresh_from_db()
        # Only doc existed; after deletion no docs remain → status resets to NEW.
        assert rag.rag_status == GraphRag.GraphRagStatus.NEW

# ---------------------------------------------------------------------------
# 5. update_index_config
# ---------------------------------------------------------------------------


class TestUpdateIndexConfig:
    def test_changing_chunk_size_outdates_completed_docs_and_rag(
        self, source_collection, test_embedding_config, llm_config
    ):
        # Create doc BEFORE graphrag so it is auto-linked.
        doc = _make_doc(source_collection, "_uic_c")
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        rag.graph_rag_documents.filter(document_id=doc.document_id).update(
            status=S.COMPLETED
        )
        rag.rag_status = GraphRag.GraphRagStatus.COMPLETED
        rag.save(update_fields=["rag_status"])

        updated_rag = GraphRagService.update_index_config(
            graph_rag_id=rag.graph_rag_id,
            data={"chunk_size": 999},
        )

        updated_rag.refresh_from_db()
        assert updated_rag.rag_status == GraphRag.GraphRagStatus.OUTDATED
        assert "index_config_changed" in updated_rag.outdated_reasons
        assert updated_rag.graph_rag_documents.get(document_id=doc.document_id).status == S.OUTDATED

    @pytest.mark.parametrize(
        ("data", "stored"),
        [
            ({"chunk_overlap": 600}, (1200, 600)),
            ({"chunk_size": 200}, (200, 100)),
            ({"chunk_size": 10000, "chunk_overlap": 5000}, (10000, 5000)),
        ],
        ids=[
            "overlap-half-the-stored-size",
            "size-twice-the-stored-overlap",
            "largest-size-and-overlap",
        ],
    )
    def test_chunking_within_the_rule_is_stored(
        self, source_collection, test_embedding_config, llm_config, data, stored
    ):
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )

        GraphRagService.update_index_config(graph_rag_id=rag.graph_rag_id, data=data)

        rag.index_config.refresh_from_db()
        assert (rag.index_config.chunk_size, rag.index_config.chunk_overlap) == stored

    @pytest.mark.parametrize(
        ("data", "fields"),
        [
            ({"chunk_overlap": 601}, ["chunk_overlap"]),
            ({"chunk_size": 199}, ["chunk_overlap"]),
            ({"chunk_size": 5001, "chunk_overlap": 5000}, ["chunk_overlap"]),
            ({"chunk_size": 10001}, ["chunk_size"]),
        ],
        ids=[
            "overlap-over-half-the-stored-size",
            "size-under-twice-the-stored-overlap",
            "one-token-step",
            "size-above-maximum",
        ],
    )
    def test_chunking_breaking_the_rule_is_refused_and_not_stored(
        self, source_collection, test_embedding_config, llm_config, data, fields
    ):
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )

        with pytest.raises(InvalidChunkParametersException) as raised:
            GraphRagService.update_index_config(graph_rag_id=rag.graph_rag_id, data=data)

        assert list(raised.value.detail) == fields
        rag.index_config.refresh_from_db()
        assert (rag.index_config.chunk_size, rag.index_config.chunk_overlap) == (1200, 100)
