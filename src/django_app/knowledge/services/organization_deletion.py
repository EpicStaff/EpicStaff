from django.db.models import QuerySet
from loguru import logger
from rbac.governance.delete_collector import ModelCount
from rbac.governance.organization_deletion import OrganizationDeletionCounts, PostCommitCleanup
from rbac.models import Organization

from knowledge.models import (
    DocumentContent,
    DocumentMetadata,
    GraphRag,
    GraphRagIndexConfig,
    SourceCollection,
)
from knowledge.services.document_content_storage import DocumentContentStorage
from knowledge.services.graph_rag_service import GraphRagService

KNOWLEDGE_RESOURCE_NAMES: dict[str, str] = {
    # org cascade -- direct
    "knowledge.SourceCollection": "knowledge_collections",
    "knowledge.DocumentMetadata": "knowledge_documents",
    "knowledge.DocumentContent": "knowledge_documents",
}

# Listed so the coverage-guard tests can tell "known, meant to be silent" apart from
# "nobody mapped this yet".
KNOWLEDGE_EXCLUDED_RESOURCE_LABELS: frozenset[str] = frozenset(
    {
        # RAG family -- NaiveRag/GraphRag/BaseRagType and their own descendants,
        # implied by the already-mapped "knowledge_collections" (they all chain
        # back to a SourceCollection via BaseRagType.source_collection, CASCADE):
        "knowledge.BaseRagType",
        "knowledge.NaiveRag",
        "knowledge.NaiveRagDocumentConfig",
        "knowledge.NaiveRagChunk",
        "knowledge.NaiveRagEmbedding",
        "knowledge.NaiveRagPreviewChunk",
        "knowledge.GraphRag",
        "knowledge.GraphRagDocument",
    }
)


class KnowledgeOrganizationDeletion:
    """Count and sweep an organization's knowledge collections, their stored document content and GraphRAG indexes."""

    def resource_names(self) -> dict[str, str]:
        return dict(KNOWLEDGE_RESOURCE_NAMES)

    def excluded_resource_labels(self) -> frozenset[str]:
        return KNOWLEDGE_EXCLUDED_RESOURCE_LABELS

    def count_external_artifacts(self, organization: Organization) -> dict[str, int]:
        # The stored document files are counted by `count`, from the rows that name them.
        return {}

    def count(self, organization: Organization) -> OrganizationDeletionCounts:
        """Count what `sweep` would remove, without writing anything."""
        collections = self._collections(organization)

        by_model: list[ModelCount] = []
        collection_ids = list(collections.values_list("pk", flat=True))
        if collection_ids:
            by_model.append(
                ModelCount(model=SourceCollection._meta.label, count=len(collection_ids))
            )

        document_queryset = DocumentMetadata.all_objects.filter(
            source_collection_id__in=collection_ids
        )
        document_count = document_queryset.count()
        if document_count:
            by_model.append(ModelCount(model=DocumentMetadata._meta.label, count=document_count))

        # Predict which DocumentContent rows become unreferenced once the
        # sweep removes this organization's own DocumentMetadata, by excluding
        # rather than deleting those rows.
        content_ids = list(
            document_queryset.exclude(document_content__isnull=True)
            .values_list("document_content_id", flat=True)
            .distinct()
        )
        unreferenced_count = 0
        if content_ids:
            referenced_elsewhere = set(
                DocumentMetadata.all_objects.filter(document_content_id__in=content_ids)
                .exclude(source_collection_id__in=collection_ids)
                .values_list("document_content_id", flat=True)
                .distinct()
            )
            unreferenced_count = len(set(content_ids) - referenced_elsewhere)
        if unreferenced_count:
            by_model.append(ModelCount(model=DocumentContent._meta.label, count=unreferenced_count))

        return OrganizationDeletionCounts(by_model=by_model)

    def sweep(self, organization: Organization) -> PostCommitCleanup:
        """Hard-delete the organization's knowledge collections and their now-unreferenced content.

        Runs after the tables participant has purged the organization's storage prefix
        (`knowledge` follows `tables` in INSTALLED_APPS). Stored document files no
        document refers to any more, and the knowledge service's GraphRAG index files,
        are deleted after commit; a failure there is only logged, since no row points at
        them.
        """
        collections = self._collections(organization)
        collection_ids = list(collections.values_list("pk", flat=True))
        content_ids = list(
            DocumentMetadata.all_objects.filter(source_collection_id__in=collection_ids)
            .exclude(document_content__isnull=True)
            .values_list("document_content_id", flat=True)
            .distinct()
        )

        # GraphRAG index files live under graphrag/rag_<id>/, outside the org's
        # prefix, and are keyed by an id that goes with the collections. The
        # index configs are a forward link the Collector doesn't follow.
        # all_objects: a binned collection's GraphRAGs are binned with it.
        graph_rags = GraphRag.all_objects.filter(
            base_rag_type__source_collection_id__in=collection_ids
        )
        graph_rag_ids = list(graph_rags.values_list("graph_rag_id", flat=True))
        index_config_ids = list(
            graph_rags.exclude(index_config__isnull=True).values_list("index_config_id", flat=True)
        )

        # A bulk QuerySet.delete() bypasses SoftDeleteMixin.delete(), so this
        # hard-deletes instead of using the recycle bin: a permanently
        # deleted organization must not leave its knowledge content behind.
        collections.delete()
        GraphRagIndexConfig.objects.filter(pk__in=index_config_ids).delete()

        unreferenced_object_keys = DocumentContentStorage.delete_unreferenced_rows(content_ids)

        def clean_up_after_commit() -> None:
            DocumentContentStorage.delete(unreferenced_object_keys)
            self._clean_up_graph_rag_indexes(graph_rag_ids)

        return clean_up_after_commit

    @staticmethod
    def _collections(organization: Organization) -> QuerySet:
        """Return the collections `count` and `sweep` both enumerate, so the two can never disagree."""
        # all_objects, not the soft-delete-filtered objects: a collection
        # soft-deleted before this delete started must still be swept, or its
        # DocumentContent survives as an orphan.
        return SourceCollection.all_objects.filter(org=organization)

    @staticmethod
    def _clean_up_graph_rag_indexes(graph_rag_ids: list[int]) -> None:
        """Delete the knowledge service's index files of the organization's GraphRAGs, logging rather than raising."""
        if not graph_rag_ids:
            return
        try:
            GraphRagService.delete_indexes(graph_rag_ids)
        except Exception as exc:
            logger.error(
                "KnowledgeOrganizationDeletion graph_rag_index_cleanup_failed "
                "graph_rag_ids={graph_rag_ids} error={error}",
                graph_rag_ids=graph_rag_ids,
                error=exc,
            )
