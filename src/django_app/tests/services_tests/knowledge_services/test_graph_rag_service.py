"""
Integration tests for GraphRagService and GraphRag.update_rag_status.
Real DB, no mocking — these services touch neither Redis nor LLM APIs.
"""

import pytest
from rest_framework.exceptions import ValidationError

from tables.models.knowledge_models import (
    DocumentContent,
    DocumentMetadata,
    BaseRagType,
    GraphRag,
    GraphRagDocument,
    GraphRagIndexConfig,
)
from tables.services.knowledge_services.graph_rag_service import GraphRagService
from tables.exceptions import (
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
            ([S.OUTDATED], None, "outdated"),
            # GraphRag has no PARTIAL status: completed + failed is completed.
            ([S.COMPLETED, S.FAILED], None, "completed"),
            # A rag that lost all its documents goes back to new, whatever it was.
            ([], "was-completed", "new"),
            ([S.NEW], "indexing", "processing"),
            ([S.COMPLETED], "outdated-reason", "outdated"),
        ],
        ids=[
            "completed", "failed", "outdated", "completed-and-failed", "no-documents",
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

    def test_update_with_different_provider_outdates_rag_and_completed_docs(
        self,
        source_collection,
        multiple_documents,
        test_embedding_config,
        other_provider_embedding_config,
        llm_config,
    ):
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        # Mark all docs COMPLETED
        rag.graph_rag_documents.update(status=S.COMPLETED)

        # Update with a different-provider embedder — this previously failed if _update_rag
        # had a missing argument. Assert it does NOT raise.
        updated_rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=other_provider_embedding_config.pk,
            llm_id=llm_config.pk,
        )

        updated_rag.refresh_from_db()
        assert updated_rag.rag_status == GraphRag.GraphRagStatus.OUTDATED
        assert "changed_embedding_config" in updated_rag.outdated_reasons

        outdated_count = updated_rag.graph_rag_documents.filter(
            status=S.OUTDATED
        ).count()
        assert outdated_count == len(multiple_documents)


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
        assert isinstance(result["removed_document_ids"], list)
        assert doc_a.document_id in result["removed_document_ids"]

        remaining_statuses = set(
            rag.graph_rag_documents.values_list("status", flat=True)
        )
        assert S.OUTDATED in remaining_statuses

    def test_remove_all_indexed_docs_gives_new_status(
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

    def test_removing_new_doc_does_not_outdate(
        self, source_collection, test_embedding_config, llm_config
    ):
        """Removing a NEW (unindexed) doc should not cause OUTDATED."""
        # Create doc BEFORE creating the GraphRag so it is auto-linked.
        doc = _make_doc(source_collection, "_rnew")
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        # leave doc status as NEW (default)

        GraphRagService.remove_documents_from_graph_rag(
            graph_rag_id=rag.graph_rag_id,
            document_ids=[doc.document_id],
        )

        rag.refresh_from_db()
        assert rag.rag_status != GraphRag.GraphRagStatus.OUTDATED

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

    def test_removing_last_new_doc_gives_new(
        self, source_collection, test_embedding_config, llm_config
    ):
        """Removing the only (NEW) doc from a graphrag leaves it NEW."""
        # Create doc BEFORE graphrag so it is auto-linked.
        doc = _make_doc(source_collection, "_dd_new_only")
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        # doc is linked as NEW (default)

        GraphRagService.delete_document(
            graph_rag_id=rag.graph_rag_id, document_id=doc.document_id
        )

        rag.refresh_from_db()
        assert rag.rag_status == GraphRag.GraphRagStatus.NEW

    def test_not_linked_id_raises(
        self, source_collection, test_embedding_config, llm_config
    ):
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        with pytest.raises(GraphRagDocumentNotFoundException):
            GraphRagService.delete_document(
                graph_rag_id=rag.graph_rag_id, document_id=999999
            )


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
        outdated_docs = updated_rag.graph_rag_documents.filter(
            status=S.OUTDATED
        ).count()
        assert outdated_docs >= 1

    @pytest.mark.parametrize(
        ("data", "stored"),
        [
            ({"chunk_overlap": 600}, (1200, 600)),
            ({"chunk_size": 200}, (200, 100)),
            ({"chunk_size": 100, "chunk_overlap": 0}, (100, 0)),
            ({"chunk_size": 10000, "chunk_overlap": 5000}, (10000, 5000)),
        ],
        ids=[
            "overlap-half-the-stored-size",
            "size-twice-the-stored-overlap",
            "zero-overlap-is-not-the-stored-one",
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
            ({"chunk_size": 99, "chunk_overlap": 0}, ["chunk_size"]),
            ({"chunk_size": 10000, "chunk_overlap": 5001}, ["chunk_overlap"]),
        ],
        ids=[
            "overlap-over-half-the-stored-size",
            "size-under-twice-the-stored-overlap",
            "one-token-step",
            "size-above-maximum",
            "size-below-minimum",
            "overlap-above-maximum",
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

    def test_chunk_overlap_gte_chunk_size_raises(
        self, source_collection, test_embedding_config, llm_config
    ):
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=source_collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        with pytest.raises(InvalidChunkParametersException):
            GraphRagService.update_index_config(
                graph_rag_id=rag.graph_rag_id,
                data={"chunk_size": 100, "chunk_overlap": 100},
            )
