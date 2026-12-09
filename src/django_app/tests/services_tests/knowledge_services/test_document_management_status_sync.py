"""
Integration tests for DocumentManagementService focusing on RAG status sync
after document deletion. Real DB, no mocking.
"""

import pytest

from tables.models.knowledge_models import (
    SourceCollection,
    DocumentMetadata,
    BaseRagType,
    NaiveRag,
    NaiveRagDocumentConfig,
    GraphRag,
    GraphRagDocument,
)
from tables.services.knowledge_services.document_management_service import (
    DocumentManagementService,
)
from tables.services.knowledge_services.graph_rag_service import GraphRagService
from tests.knowledge_content import stored_document_content

pytestmark = pytest.mark.django_db

NS = NaiveRagDocumentConfig.NaiveRagDocumentStatus
GS = GraphRagDocument.Status


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_collection(default_org, suffix=""):
    """Each test gets an isolated collection to avoid cross-test conflicts."""
    return SourceCollection.objects.create(
        collection_name=f"dm_coll{suffix}", org=default_org
    )


def _make_doc(collection, suffix=""):
    content = stored_document_content(b"dm doc content")
    return DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=content,
        file_name=f"dm_doc{suffix}.pdf",
        file_type="pdf",
        file_size=512,
    )


def _make_naive_rag(collection, embedding_config):
    """
    Creates a NaiveRag. Note: the naive_rag_signals post_save will auto-initialize
    configs for any documents already in the collection at creation time.
    """
    base = BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.NAIVE
    )
    return NaiveRag.objects.create(
        base_rag_type=base,
        embedder=embedding_config,
        rag_status=NaiveRag.NaiveRagStatus.NEW,
    )


# ---------------------------------------------------------------------------
# 1. delete_document — single document syncs both RAG types
# ---------------------------------------------------------------------------


class TestDeleteDocumentSync:
    def test_deleting_doc_with_new_graph_rag_link_does_not_outdate(
        self, test_embedding_config, llm_config, default_org
    ):
        """Deleting a NEW (unindexed) GraphRag document should not outdate the rag."""
        collection = _make_collection(default_org, "_dg_new")
        doc = _make_doc(collection, "_dg_new")
        rag = GraphRagService.create_or_update_graph_rag(
            collection_id=collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        # doc is linked as NEW (default)

        DocumentManagementService.delete_document(document_id=doc.document_id)

        rag.refresh_from_db()
        assert rag.rag_status == GraphRag.GraphRagStatus.NEW

    def test_deleting_doc_syncs_both_naive_and_graph_rag(
        self, test_embedding_config, llm_config, default_org
    ):
        """
        A document in a collection with both a NaiveRag and a GraphRag.
        When the only NaiveRag doc is deleted → NaiveRag→NEW.
        When one of two GraphRag docs is deleted → GraphRag→OUTDATED.
        """
        collection = _make_collection(default_org, "_dboth")
        # Create docs FIRST so both RAG types auto-link them.
        doc = _make_doc(collection, "_dboth_main")
        doc_extra = _make_doc(collection, "_dboth_extra")  # extra for graph_rag

        naive_rag = _make_naive_rag(collection, test_embedding_config)
        # Signal auto-created configs for both docs — flip only doc's config to COMPLETED.
        naive_config = NaiveRagDocumentConfig.objects.get(
            naive_rag=naive_rag, document=doc
        )
        naive_config.status = NS.COMPLETED
        naive_config.save(update_fields=["status"])
        naive_rag.rag_status = NaiveRag.NaiveRagStatus.COMPLETED
        naive_rag.save(update_fields=["rag_status"])

        graph_rag = GraphRagService.create_or_update_graph_rag(
            collection_id=collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        # Both doc and doc_extra are linked; mark both COMPLETED.
        graph_rag.graph_rag_documents.update(status=GS.COMPLETED)
        graph_rag.rag_status = GraphRag.GraphRagStatus.COMPLETED
        graph_rag.save(update_fields=["rag_status"])

        # Delete only `doc`; doc_extra remains for graph_rag.
        DocumentManagementService.delete_document(document_id=doc.document_id)

        naive_rag.refresh_from_db()
        graph_rag.refresh_from_db()
        # naive_rag: doc was the only COMPLETED config → removed → NEW
        assert naive_rag.rag_status == NaiveRag.NaiveRagStatus.NEW
        # graph_rag: doc was COMPLETED, doc_extra remains → OUTDATED
        assert graph_rag.rag_status == GraphRag.GraphRagStatus.OUTDATED
        surviving_link = graph_rag.graph_rag_documents.get(document_id=doc_extra.document_id)
        assert surviving_link.status == GS.OUTDATED


# ---------------------------------------------------------------------------
# 2. delete_documents_batch
# ---------------------------------------------------------------------------


class TestDeleteDocumentsBatchSync:
    def test_batch_delete_recomputes_both_rag_types(
        self, test_embedding_config, llm_config, default_org
    ):
        """Batch delete spanning both a NaiveRag and a GraphRag: both recompute."""
        collection = _make_collection(default_org, "_batch")
        doc_naive = _make_doc(collection, "_batch_naive")
        # doc_graph_keep remains in the collection after batch delete → graph_rag OUTDATED.
        doc_graph_keep = _make_doc(collection, "_batch_graph_keep")
        doc_graph_del = _make_doc(collection, "_batch_graph_del")

        naive_rag = _make_naive_rag(collection, test_embedding_config)
        naive_config = NaiveRagDocumentConfig.objects.get(
            naive_rag=naive_rag, document=doc_naive
        )
        naive_config.status = NS.COMPLETED
        naive_config.save(update_fields=["status"])
        naive_rag.rag_status = NaiveRag.NaiveRagStatus.COMPLETED
        naive_rag.save(update_fields=["rag_status"])

        graph_rag = GraphRagService.create_or_update_graph_rag(
            collection_id=collection.collection_id,
            embedder_id=test_embedding_config.pk,
            llm_id=llm_config.pk,
        )
        # Mark all linked graph_rag docs as COMPLETED.
        graph_rag.graph_rag_documents.update(status=GS.COMPLETED)
        graph_rag.rag_status = GraphRag.GraphRagStatus.COMPLETED
        graph_rag.save(update_fields=["rag_status"])

        # Batch-delete doc_naive and doc_graph_del; doc_graph_keep remains.
        DocumentManagementService.delete_documents_batch(
            document_ids=[doc_naive.document_id, doc_graph_del.document_id]
        )

        naive_rag.refresh_from_db()
        graph_rag.refresh_from_db()
        # naive_rag: doc_naive was the only COMPLETED config → removed → back to NEW
        assert naive_rag.rag_status == NaiveRag.NaiveRagStatus.NEW
        # graph_rag: doc_graph_del was COMPLETED, doc_graph_keep remains → OUTDATED
        assert graph_rag.rag_status == GraphRag.GraphRagStatus.OUTDATED
        surviving_link = graph_rag.graph_rag_documents.get(document_id=doc_graph_keep.document_id)
        assert surviving_link.status == GS.OUTDATED
