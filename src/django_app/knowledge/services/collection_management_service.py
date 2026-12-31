from typing import Any, Literal

from django.db import models, transaction
from django.db.models import Avg, Count, OuterRef, Prefetch, Subquery
from django.db.models.functions import Coalesce
from loguru import logger
from rbac.authorship import record_last_edit, resolve_author
from src.shared.enums.knowledge_new import RAGStrategy
from src.shared.models import UserAction
from src.shared.models.search_config_suggestion import SuggestedCollectionMetrics
from tables.clients.errors import (
    ClientBadGatewayError,
    ClientNotAvailableError,
    ClientTimeoutError,
)
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from user_audit.context import mark_request_handled
from user_audit.recorder import record_user_action
from utils.naming import truncate_for_suffix

from knowledge.clients import KnowledgeClient
from knowledge.exceptions import (
    CollectionNotFoundException,
    GraphRagIndexNotReadyException,
    GraphRagMetricsUnavailableException,
    NaiveRagIndexNotReadyException,
    NoGraphRagForCollectionException,
    NoNaiveRagForCollectionException,
)
from knowledge.models import (
    DocumentMetadata,
    GraphRag,
    GraphRagIndexConfig,
    NaiveRag,
    SourceCollection,
)
from knowledge.models.collection_models import WIDEST_NUMBER_SUFFIX
from knowledge.models.naive_rag_models import (
    NaiveRagChunk,
    NaiveRagDocumentConfig,
    NaiveRagEmbedding,
)
from knowledge.services.document_content_storage import DocumentContentStorage
from knowledge.services.graph_rag_service import GraphRagService
from knowledge.services.naive_rag_service import NaiveRagService


class CollectionManagementService:
    """
    Service for handling source collection operations.

    Responsibilities:
    - Create, update, delete collections
    - Copy collections (without duplicating content)
    - Clean up unreferenced content
    """

    @staticmethod
    def get_collection(collection_id: int) -> SourceCollection:
        """
        Get source collection by ID.

        Args:
            collection_id: ID of the source collection

        Returns:
            SourceCollection: The source collection instance

        Raises:
            CollectionNotFoundException: If collection not found
        """
        try:
            return SourceCollection.objects.get(collection_id=collection_id)
        except SourceCollection.DoesNotExist as e:
            raise CollectionNotFoundException(collection_id) from e

    @staticmethod
    def get_collection_metrics(
        collection_id: int,
        rag_type: Literal["naive", "graph"],
    ) -> SuggestedCollectionMetrics:
        CollectionManagementService.get_collection(collection_id)
        if rag_type == "naive":
            return CollectionManagementService._get_naive_metrics(collection_id)
        return CollectionManagementService._get_graph_metrics(collection_id)

    @staticmethod
    def _get_naive_metrics(collection_id: int) -> SuggestedCollectionMetrics:
        naive_rag = NaiveRagService.get_or_none_naive_rag_by_collection(collection_id)
        if naive_rag is None:
            raise NoNaiveRagForCollectionException(collection_id)
        if naive_rag.rag_status != NaiveRag.NaiveRagStatus.COMPLETED:
            raise NaiveRagIndexNotReadyException(collection_id)
        chunk_agg = NaiveRagChunk.objects.filter(
            naive_rag_document_config__naive_rag__base_rag_type__source_collection_id=collection_id,
        ).aggregate(total=Count("chunk_id"), avg=Avg("token_count"))
        total_documents = NaiveRagDocumentConfig.objects.filter(
            naive_rag__base_rag_type__source_collection_id=collection_id,
        ).count()
        return SuggestedCollectionMetrics(
            total_documents=total_documents,
            total_chunks=chunk_agg["total"] or 0,
            avg_chunk_size=float(chunk_agg["avg"] or 0),
        )

    @staticmethod
    def _get_graph_metrics(collection_id: int) -> SuggestedCollectionMetrics:
        graph_rag = GraphRagService.get_or_none_graph_rag_by_collection(collection_id)
        if graph_rag is None:
            raise NoGraphRagForCollectionException(collection_id)
        if graph_rag.rag_status != GraphRag.GraphRagStatus.COMPLETED:
            raise GraphRagIndexNotReadyException(collection_id)
        try:
            with KnowledgeClient() as client:
                metrics = client.metrics(RAGStrategy.GRAPH, graph_rag.graph_rag_id)
        except (
            ClientNotAvailableError,
            ClientTimeoutError,
            ClientBadGatewayError,
        ) as e:
            # WARNING, not ERROR: the knowledge service logs its own failure, and the
            # caller gets a retryable 409.
            logger.warning(
                "GraphRAG metrics unavailable for collection {collection_id}: {error}",
                collection_id=collection_id,
                error=e,
            )
            raise GraphRagMetricsUnavailableException(collection_id) from e
        return SuggestedCollectionMetrics(
            total_documents=graph_rag.graph_rag_documents.count(),
            total_chunks=metrics["total_chunks"],
            avg_chunk_size=metrics["avg_chunk_size"],
        )

    @staticmethod
    @transaction.atomic
    def create_collection(
        collection_name: str | None = None,
        description: str = "",
        created_by: object = None,
        collection_origin: str | None = None,
        org_id: int | None = None,
    ) -> SourceCollection:
        """
        Create a new empty collection, recorded as a user action of the request's caller.

        Args:
            collection_name: Name for collection (auto-generated if None)
            description: LLM-facing context appended to generated knowledge tool
                descriptions (defaults to blank)
            created_by: Acting user recorded as author and last editor (no author if not
                a real user)
            collection_origin: Origin of collection (defaults to USER)
            org_id: Owning organization id (required — collection.org is NOT NULL)

        Returns:
            SourceCollection: Created collection
        """
        collection = SourceCollection.objects.create(
            collection_name=collection_name or "Untitled Collection",
            description=description or "",
            created_by=resolve_author(created_by),
            collection_origin=collection_origin or SourceCollection.SourceCollectionOrigin.USER,
            org_id=org_id,
        )
        record_last_edit(collection, created_by)
        record_user_action(action=UserAction.CREATED, org_id=collection.org_id, target=collection)

        logger.info(
            f"Created collection '{collection.collection_name}' (ID: {collection.collection_id})"
        )

        return collection

    @staticmethod
    @transaction.atomic
    def update_collection(
        collection_id: int,
        collection_name: str | None = None,
        description: str | None = None,
        user: object = None,
    ) -> SourceCollection:
        """
        Update collection name and/or description.

        Args:
            collection_id: ID of collection to update
            collection_name: New collection name (unchanged if None)
            description: New description (unchanged if None)
            user: Acting user; becomes the last editor if the name or description changed.
                Never becomes the author, even of a collection that has none. The change is
                recorded as a `renamed` (or `updated`) user action; a no-op records nothing.

        Returns:
            SourceCollection: Updated collection

        Raises:
            CollectionNotFoundException: If collection not found
        """
        collection = CollectionManagementService.get_collection(collection_id)
        state_before = (collection.collection_name, collection.description)

        update_fields = []

        if collection_name is not None:
            collection.collection_name = collection_name
            update_fields.append("collection_name")

        if description is not None:
            collection.description = description
            update_fields.append("description")

        if update_fields:
            collection.save()
        changed = (collection.collection_name, collection.description) != state_before
        if changed:
            record_last_edit(collection, user)
            renamed = collection.collection_name != state_before[0]
            record_user_action(
                action=UserAction.RENAMED if renamed else UserAction.UPDATED,
                org_id=collection.org_id,
                target=collection,
                previous_name=state_before[0] if renamed else None,
            )
        else:
            mark_request_handled()

        logger.info(f"Updated collection {collection_id} fields: {update_fields or 'none'}")

        return collection

    @staticmethod
    @transaction.atomic
    def delete_collection(collection_id: int, *, deleted_by: object | None) -> dict[str, Any]:
        """
        Move a collection and its documents to the recycle bin.

        Documents and their content stay intact so a restore brings them back;
        purge_collection() removes them for good.

        Args:
            collection_id: ID of collection to delete
            deleted_by: The user who asked for it, recorded as who deleted it.

        Returns:
            dict: Deletion summary

        Raises:
            CollectionNotFoundException: If collection not found
        """
        collection = CollectionManagementService.get_collection(collection_id)
        collection_name = collection.collection_name
        # Counted before the delete: the documents go to the bin with the collection.
        document_count = collection.documents.count()

        move_to_recycle_bin(collection, deleted_by)
        logger.info(
            "Soft-deleted collection '{}' (ID: {}) with {} documents",
            collection_name,
            collection_id,
            document_count,
        )
        return {
            "collection_id": collection_id,
            "collection_name": collection_name,
            "deleted_documents": document_count,
            "deleted_content": 0,
        }

    @staticmethod
    @transaction.atomic
    def purge_collection(collection: SourceCollection) -> dict[str, Any]:
        """
        Delete a collection for good: its documents (binned ones included), the
        DocumentContent no other document references any more (its stored files once the
        transaction commits), and its GraphRAG
        data: the GraphRagIndexConfig rows (a forward link the Collector doesn't
        follow) and, once the transaction commits, the indexes the knowledge
        service holds.

        Args:
            collection: A collection in the recycle bin.

        Returns:
            dict: Deletion summary

        Raises:
            NotInRecycleBinError: The collection is live.
        """
        collection_id = collection.collection_id
        collection_name = collection.collection_name
        # all_objects: a binned collection's documents are binned too, and the
        # default manager would skip them.
        documents = DocumentMetadata.all_objects.filter(source_collection=collection)
        document_count = documents.count()
        content_ids = list(
            documents.exclude(document_content__isnull=True).values_list(
                "document_content_id", flat=True
            )
        )

        # all_objects: the collection's GraphRAGs are binned with it.
        graph_rags = GraphRag.all_objects.filter(base_rag_type__source_collection=collection)
        graph_rag_ids = list(graph_rags.values_list("graph_rag_id", flat=True))
        index_config_ids = list(
            graph_rags.exclude(index_config__isnull=True).values_list("index_config_id", flat=True)
        )

        collection.purge()

        GraphRagIndexConfig.objects.filter(pk__in=index_config_ids).delete()
        if graph_rag_ids:
            transaction.on_commit(lambda: GraphRagService.delete_indexes(graph_rag_ids))

        unreferenced_object_keys = DocumentContentStorage.delete_unreferenced_rows(content_ids)
        DocumentContentStorage.delete_on_commit(unreferenced_object_keys)
        unreferenced_count = len(unreferenced_object_keys)

        logger.info(
            "Purged collection '{}' (ID: {}) with {} documents and {} unreferenced content records",
            collection_name,
            collection_id,
            document_count,
            unreferenced_count,
        )
        return {
            "collection_id": collection_id,
            "collection_name": collection_name,
            "deleted_documents": document_count,
            "deleted_content": unreferenced_count,
        }

    @staticmethod
    @transaction.atomic
    def bulk_delete_collections(
        collection_ids: list[int], *, deleted_by: object | None
    ) -> dict[str, Any]:
        """
        Move multiple collections to the recycle bin in a single transaction.

        Args:
            collection_ids: List of collection IDs to delete
            deleted_by: The user who asked for it, recorded as who deleted each one.

        Returns:
            dict: Deletion summary
        """
        # Each binned collection records itself; a request that binned none records nothing.
        mark_request_handled()
        if not collection_ids:
            return {
                "deleted_count": 0,
                "collections": [],
                "deleted_documents": 0,
                "deleted_content": 0,
            }

        # Fetch all collections
        collections = SourceCollection.objects.filter(collection_id__in=collection_ids)

        found_ids = [col.collection_id for col in collections]
        missing_ids = list(set(collection_ids) - set(found_ids))

        if missing_ids:
            logger.warning(f"Cannot find collections with IDs: {missing_ids}")

        # Store info before deletion
        deleted_info = [
            {
                "collection_id": col.collection_id,
                "collection_name": col.collection_name,
            }
            for col in collections
        ]

        # Counted before the delete: the documents go to the bin with their collections.
        document_count = DocumentMetadata.objects.filter(source_collection__in=collections).count()

        # Per-instance delete routes each collection through SoftDeleteMixin ->
        # DeleteService, so every collection's dependents are binned with it.
        # Documents and content stay intact for a restore.
        deleted_count = 0
        for collection in collections:
            move_to_recycle_bin(collection, deleted_by)
            deleted_count += 1

        logger.info(
            "Bulk soft-deleted {} collections with {} documents", deleted_count, document_count
        )

        return {
            "deleted_count": deleted_count,
            "collections": deleted_info,
            "deleted_documents": document_count,
            "deleted_content": 0,
        }

    @staticmethod
    @transaction.atomic
    def copy_collection(
        source_collection_id: int,
        new_collection_name: str | None = None,
        org_id: int | None = None,
        user: object = None,
    ) -> SourceCollection:
        """
        Copy a collection without duplicating binary content.
        Creates new DocumentMetadata pointing to same DocumentContent.

        Args:
            source_collection_id: ID of collection to copy
            new_collection_name: Name for new collection (auto-generated if None)
            org_id: Owning organization id of the new collection
            user: Acting user recorded as author and last editor of the copy

        Returns:
            SourceCollection: New collection instance

        Raises:
            CollectionNotFoundException: If source collection not found
        """
        # Get source collection
        source_collection = CollectionManagementService.get_collection(source_collection_id)

        if not new_collection_name:
            copy_suffix = " (Copy)"
            max_length = SourceCollection._meta.get_field("collection_name").max_length
            # Cut so the default still takes save()'s " (N)" whole when it is taken:
            # "<cut> (Copy) (1)", never a numbered name cut into "(Copy)".
            copy_base = truncate_for_suffix(
                source_collection.collection_name,
                copy_suffix + WIDEST_NUMBER_SUFFIX,
                max_length,
            ).rstrip()
            new_collection_name = copy_base + copy_suffix
        # Create new collection (name auto-deduplicated by model.save())
        new_collection = SourceCollection.objects.create(
            collection_name=new_collection_name,
            description=source_collection.description,
            org_id=org_id,
            created_by=resolve_author(user),
        )
        record_last_edit(new_collection, user)

        # Get source documents with content
        source_documents = DocumentMetadata.objects.filter(
            source_collection=source_collection
        ).select_related("document_content")

        if source_documents:
            new_collection.status = SourceCollection.SourceCollectionStatus.UPLOADING
            new_collection.save(update_fields=["status", "updated_at"])

        if not source_documents.exists():
            logger.info(
                f"Copied empty collection {source_collection_id} to {new_collection.collection_id}"
            )
            return new_collection

        # Copy metadata pointing to same content
        for source_doc in source_documents:
            DocumentMetadata.objects.create(
                source_collection=new_collection,
                file_name=source_doc.file_name,
                file_type=source_doc.file_type,
                file_size=source_doc.file_size,
                document_content=source_doc.document_content,
            )

        logger.info(
            f"Copied collection {source_collection_id} to {new_collection.collection_id} "
            f"with {source_documents.count()} documents"
        )

        return new_collection

    @staticmethod
    def naive_rag_count_annotations() -> dict[str, Any]:
        """Return the count annotations for a ``NaiveRag`` queryset.

        Chunks and embeddings are counted in correlated subqueries, so the outer
        query never joins both: that join would multiply their rows per document
        config. ``all_objects`` makes the counts include soft-deleted (binned) rows.
        """

        def count_per_naive_rag(model: type[models.Model]) -> Coalesce:
            per_rag = (
                model.all_objects.filter(naive_rag_document_config__naive_rag=OuterRef("pk"))
                .order_by()
                .values("naive_rag_document_config__naive_rag")
                .annotate(count=Count("pk"))
                .values("count")
            )
            return Coalesce(Subquery(per_rag), 0)

        return {
            "document_configs_count": Count("naive_rag_configs", distinct=True),
            "chunks_count": count_per_naive_rag(NaiveRagChunk),
            "embeddings_count": count_per_naive_rag(NaiveRagEmbedding),
        }

    @staticmethod
    def rag_configurations_prefetch():
        """Prefetch chain for the full RAG summary; spread into
        ``queryset.prefetch_related(*...())``.

        Loads rag_types with their naive_rags/graph_rags and annotates the count
        fields (document_configs/chunks/embeddings/documents) in SQL, so the
        summary builder never loads those rows.
        """
        naive_rag_qs = NaiveRag.objects.select_related("embedder").annotate(
            **CollectionManagementService.naive_rag_count_annotations()
        )
        graph_rag_qs = GraphRag.objects.select_related("embedder", "llm").annotate(
            documents_count=Count("graph_rag_documents")
        )
        return (
            "rag_types",
            Prefetch("rag_types__naive_rags", queryset=naive_rag_qs),
            Prefetch("rag_types__graph_rags", queryset=graph_rag_qs),
        )

    @staticmethod
    def brief_rag_configurations_prefetch():
        """Prefetch chain for the ``rag_id``/``rag_type``/``status`` summary of many collections.

        Leaves out the RAGs' JSON and array columns, which a list of collections does not show.
        """
        return (
            Prefetch(
                "rag_types__naive_rags",
                queryset=NaiveRag.objects.only("base_rag_type", "rag_status"),
            ),
            Prefetch(
                "rag_types__graph_rags",
                queryset=GraphRag.objects.only("base_rag_type", "rag_status"),
            ),
        )

    @staticmethod
    def get_rag_configurations(collection_id: int) -> list[dict[str, Any]]:
        """
        Get all RAG configurations for a collection.

        This method aggregates all RAG implementations (NaiveRag, GraphRag, etc.)
        for a given collection, returning summary data for each.

        Args:
            collection_id: ID of the source collection

        Returns:
            List[Dict]: List of RAG configuration summaries, each containing:
                - rag_id: ID of the specific RAG implementation
                - rag_type: Type of RAG ("naive", "graph", etc.)
                - status
                - is_ready_for_indexing
                - embedder_name
                - embedder_id
                - document_configs_count
                - chunks_count
                - embeddings_count
                - created_at
                - updated_at
        """
        # Validate collection exists
        try:
            collection = SourceCollection.objects.prefetch_related(
                *CollectionManagementService.rag_configurations_prefetch()
            ).get(collection_id=collection_id)
        except SourceCollection.DoesNotExist as e:
            raise CollectionNotFoundException(collection_id) from e

        rag_configurations = []
        for base_rag_type in collection.rag_types.all():
            for naive_rag in base_rag_type.naive_rags.all():
                rag_configurations.append(
                    CollectionManagementService._get_naive_rag_summary(naive_rag)
                )
            for graph_rag in base_rag_type.graph_rags.all():
                rag_configurations.append(
                    CollectionManagementService._get_graph_rag_summary(graph_rag)
                )
        return rag_configurations

    @staticmethod
    def _get_naive_rag_summary(naive_rag: NaiveRag) -> dict[str, Any]:
        """
        Get summary data for a NaiveRag configuration.

        Args:
            naive_rag: NaiveRag instance with the count annotations and
                ``embedder`` prefetched by the caller's queryset
                (``rag_configurations_prefetch`` or the detail serializer's
                direct query).

        Returns:
            Dict with NaiveRag summary
        """
        document_configs_count = naive_rag.document_configs_count
        chunks_count = naive_rag.chunks_count
        embeddings_count = naive_rag.embeddings_count

        # Determine if ready for indexing
        is_ready_for_indexing = (
            naive_rag.embedder is not None
            and naive_rag.embedder.active
            and document_configs_count > 0
        )

        return {
            "rag_id": naive_rag.naive_rag_id,
            "rag_type": "naive",
            "status": naive_rag.rag_status,
            "outdated_reasons": naive_rag.outdated_reasons,
            "indexing_usage": naive_rag.indexing_usage,
            "is_ready_for_indexing": is_ready_for_indexing,
            "embedder_name": (naive_rag.embedder.custom_name if naive_rag.embedder else None),
            "embedder_id": naive_rag.embedder.id if naive_rag.embedder else None,
            "document_configs_count": document_configs_count,
            "chunks_count": chunks_count,
            "embeddings_count": embeddings_count,
            "indexing_document_config_ids": naive_rag.indexing_document_config_ids,
            "processed_at": naive_rag.processed_at,
            "created_at": naive_rag.created_at,
            "updated_at": naive_rag.updated_at,
        }

    @staticmethod
    def _get_graph_rag_summary(graph_rag: GraphRag) -> dict[str, Any]:
        """
        Get summary data for a GraphRag configuration.

        Args:
            graph_rag: GraphRag instance with ``documents_count`` and the
                ``embedder``/``llm`` relations provided by the caller's queryset
                (``rag_configurations_prefetch`` or the detail serializer's
                direct query).

        Returns:
            Dict with GraphRag summary
        """
        # documents_count is annotated on the queryset by the caller
        documents_count = graph_rag.documents_count

        # Determine if ready for indexing
        is_ready_for_indexing = (
            graph_rag.embedder is not None
            and graph_rag.embedder.active
            and graph_rag.llm is not None
            and graph_rag.llm.active
            and documents_count > 0
        )

        return {
            "rag_id": graph_rag.graph_rag_id,
            "rag_type": "graph",
            "status": graph_rag.rag_status,
            "outdated_reasons": graph_rag.outdated_reasons,
            "indexing_usage": graph_rag.indexing_usage,
            "is_ready_for_indexing": is_ready_for_indexing,
            "embedder_name": (graph_rag.embedder.custom_name if graph_rag.embedder else None),
            "embedder_id": graph_rag.embedder.id if graph_rag.embedder else None,
            "llm_name": graph_rag.llm.custom_name if graph_rag.llm else None,
            "llm_id": graph_rag.llm.id if graph_rag.llm else None,
            "documents_count": documents_count,
            "processing_document_ids": list(graph_rag.indexing_document_config_ids),
            "message": graph_rag.error_message,
            "processed_at": graph_rag.processed_at,
            "created_at": graph_rag.created_at,
            "updated_at": graph_rag.updated_at,
        }
