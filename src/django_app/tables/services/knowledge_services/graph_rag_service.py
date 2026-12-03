from typing import Any

from ai_models.models import EmbeddingConfig, LLMConfig
from django.db import transaction
from django.db.models import Q
from loguru import logger
from rest_framework.exceptions import ValidationError
from src.shared.enums.knowledge_new import RAGStrategy
from src.shared.models import UserAction
from tables.clients import KnowledgeClient
from tables.clients.errors import ClientError, ClientNotAvailableError, ClientTimeoutError
from tables.constants.knowledge_constants import (
    DOCUMENT_CONTENT_CHANGED_REASON,
    GRAPHRAG_DEFAULT_CHUNK_OVERLAP,
    GRAPHRAG_DEFAULT_CHUNK_SIZE,
    GRAPHRAG_DEFAULT_CHUNK_STRATEGY,
    GRAPHRAG_DEFAULT_ENTITY_TYPES,
    GRAPHRAG_DEFAULT_INPUT_FILE_TYPE,
    GRAPHRAG_DEFAULT_MAX_CLUSTER_SIZE,
    GRAPHRAG_DEFAULT_MAX_GLEANINGS,
    GRAPHRAG_MAX_CHUNK_OVERLAP,
    GRAPHRAG_MAX_CHUNK_SIZE,
    GRAPHRAG_MIN_CHUNK_OVERLAP,
    GRAPHRAG_MIN_CHUNK_SIZE,
)
from tables.exceptions import (
    CollectionNotFoundException,
    EmbedderNotFoundException,
    GraphRagDocumentNotFoundException,
    GraphRagNotFoundException,
    InvalidChunkParametersException,
    InvalidGraphRagParametersException,
    LLMConfigNotFoundException,
)
from tables.models.knowledge_models import (
    BaseRagType,
    DocumentMetadata,
    GraphRag,
    GraphRagDocument,
    GraphRagIndexConfig,
    SourceCollection,
)
from tables.services.knowledge_services.chunking_rules import chunk_size_and_overlap_errors
from tables.services.knowledge_services.collection_last_edit import (
    record_collection_edits,
    record_rag_change,
)
from user_audit.recorder import record_user_action

_INDEX_CLEANUP_TIMEOUT_SECONDS = 5.0


class GraphRagService:
    """
    Service for GraphRag operations.

    Handles:
    - Creating GraphRag with default index configuration
    - Managing index configuration (single update for all nested configs)
    - Managing documents in GraphRag
    - Deleting GraphRag
    """

    @staticmethod
    def _get_collection(collection_id: int) -> SourceCollection:
        """Get collection by ID."""
        try:
            return SourceCollection.objects.get(collection_id=collection_id)
        except SourceCollection.DoesNotExist as e:
            raise CollectionNotFoundException(collection_id) from e

    @staticmethod
    def _get_embedder(embedder_id: int) -> EmbeddingConfig:
        """Get embedder by ID."""
        try:
            return EmbeddingConfig.objects.get(pk=embedder_id)
        except EmbeddingConfig.DoesNotExist as e:
            raise EmbedderNotFoundException(embedder_id) from e

    @staticmethod
    def _get_llm_config(llm_id: int) -> LLMConfig:
        """Get LLM config by ID."""
        try:
            return LLMConfig.objects.get(pk=llm_id)
        except LLMConfig.DoesNotExist as e:
            raise LLMConfigNotFoundException(llm_id) from e

    @staticmethod
    def get_graph_rag(graph_rag_id: int) -> GraphRag:
        """Get GraphRag by ID with related objects."""
        try:
            return GraphRag.objects.select_related(
                "base_rag_type",
                "base_rag_type__source_collection",
                "embedder",
                "llm",
                "index_config",
            ).get(graph_rag_id=graph_rag_id)
        except GraphRag.DoesNotExist as e:
            raise GraphRagNotFoundException(graph_rag_id) from e

    @staticmethod
    def get_or_none_graph_rag_by_collection(collection_id: int) -> GraphRag | None:
        """
        Get GraphRag for a collection, or None if doesn't exist.
        """
        try:
            base_rag = BaseRagType.objects.get(
                source_collection_id=collection_id, rag_type=BaseRagType.RagType.GRAPH
            )
            return GraphRag.objects.select_related(
                "embedder",
                "llm",
                "index_config",
            ).get(base_rag_type=base_rag)
        except (BaseRagType.DoesNotExist, GraphRag.DoesNotExist):
            return None

    @staticmethod
    def _mark_completed_documents_outdated(graph_rag: GraphRag) -> int:
        return graph_rag.graph_rag_documents.filter(
            status=GraphRagDocument.Status.COMPLETED
        ).update(status=GraphRagDocument.Status.OUTDATED)

    @staticmethod
    def _create_default_index_config() -> GraphRagIndexConfig:
        """Create default index configuration."""
        index_config = GraphRagIndexConfig.objects.create(
            # Input config
            file_type=GRAPHRAG_DEFAULT_INPUT_FILE_TYPE,
            # Chunking config
            chunk_size=GRAPHRAG_DEFAULT_CHUNK_SIZE,
            chunk_overlap=GRAPHRAG_DEFAULT_CHUNK_OVERLAP,
            chunk_strategy=GRAPHRAG_DEFAULT_CHUNK_STRATEGY,
            # Entity extraction config
            entity_types=GRAPHRAG_DEFAULT_ENTITY_TYPES.copy(),
            max_gleanings=GRAPHRAG_DEFAULT_MAX_GLEANINGS,
            # Cluster config
            max_cluster_size=GRAPHRAG_DEFAULT_MAX_CLUSTER_SIZE,
        )

        return index_config

    @classmethod
    def _create_rag(
        cls,
        collection: SourceCollection,
        embedding_config: EmbeddingConfig,
        llm_config: LLMConfig,
    ) -> GraphRag:
        index_config = cls._create_default_index_config()
        base_rag_type = BaseRagType.objects.create(
            source_collection=collection, rag_type=BaseRagType.RagType.GRAPH
        )
        rag = GraphRag.objects.create(
            base_rag_type=base_rag_type,
            embedder=embedding_config,
            llm=llm_config,
            index_config=index_config,
        )

        all_documents = collection.documents.iterator(chunk_size=100)
        graph_rag_documents = [
            GraphRagDocument(graph_rag=rag, document=d)
            for d in all_documents
        ]  # fmt: off
        GraphRagDocument.objects.bulk_create(graph_rag_documents, batch_size=100)

        logger.info(
            f"Created GraphRag {rag.graph_rag_id} "
            f"for collection {collection.collection_id} with {len(graph_rag_documents)} documents."
        )

        return rag

    @classmethod
    def _update_rag(
        cls,
        rag: GraphRag,
        collection: SourceCollection,
        embedding_config: EmbeddingConfig,
        llm_config: LLMConfig,
    ) -> GraphRag:
        updated_fields = set()
        embedding_provider_changed = (
            rag.embedder is None
            or rag.embedder.model.embedding_provider != embedding_config.model.embedding_provider
        )

        if rag.embedder is None or rag.embedder.pk != embedding_config.pk:
            if embedding_provider_changed:
                rag.rag_status = rag.GraphRagStatus.OUTDATED
                rag.add_outdated_reason(
                    "changed_embedding_config",
                    "Embedding config was changed.",
                )
                updated_fields.update(["rag_status", "outdated_reasons"])
            rag.embedder = embedding_config
            updated_fields.add("embedder")

        if rag.llm is None or rag.llm.pk != llm_config.pk:
            rag.llm = llm_config
            updated_fields.add("llm")

        rag.save(update_fields=updated_fields)

        if embedding_provider_changed:
            (
                rag.graph_rag_documents.filter(
                    ~Q(graph_rag_document_id__in=rag.indexing_document_config_ids),
                    status=GraphRagDocument.Status.COMPLETED,
                ).update(status=GraphRagDocument.Status.OUTDATED)
            )

        logger.info(
            f"Updated GraphRag {rag.graph_rag_id} for collection {collection.collection_id}"
        )

        return rag

    @classmethod
    @transaction.atomic
    def create_or_update_graph_rag(
        cls,
        collection_id: int,
        embedder_id: int,
        llm_id: int,
        *,
        user: object | None = None,
    ) -> GraphRag:
        """
        Create new GraphRag or update existing one.
        On create: sets up default index config and auto-adds all documents from collection.
        On update: only updates embedder and llm; index config and documents are left untouched.
        Records a created RAG as a `created` user action under its collection, and a model
        change as the collection `updated`; an unchanged RAG records nothing.

        Args:
            collection_id: ID of source collection
            embedder_id: ID of embedder to use
            llm_id: ID of LLM config to use (for entity extraction)
            user: Acting user, recorded as the collection's last editor when the RAG is
                created or its embedder or LLM changes

        Returns:
            GraphRag instance (new or updated)

        Raises:
            CollectionNotFoundException: If collection not found
            EmbedderNotFoundException: If embedder not found
            LLMConfigNotFoundException: If LLM config not found
        """
        collection = cls._get_collection(collection_id)
        embedding_config = cls._get_embedder(embedder_id)
        llm_config = cls._get_llm_config(llm_id)

        rag = cls.get_or_none_graph_rag_by_collection(collection_id)
        if rag:
            models_before = (rag.embedder_id, rag.llm_id)
            rag = cls._update_rag(rag, collection, embedding_config, llm_config)
            changed = (rag.embedder_id, rag.llm_id) != models_before
            record_rag_change(collection, changed=changed)
        else:
            rag = cls._create_rag(collection, embedding_config, llm_config)
            changed = True
            record_user_action(
                action=UserAction.CREATED, org_id=collection.org_id, target=rag, parent=collection
            )
        if changed:
            record_collection_edits([collection_id], user)

        return rag

    @staticmethod
    def validate_chunk_params(chunk_size: int, chunk_overlap: int) -> None:
        """Check a GraphRAG chunk size and overlap against the GraphRAG chunking rule.

        The single rule for GraphRAG index configs, used by the index-config update and
        the collection import: the size and overlap within their bounds, and the overlap
        at most `chunking_rules.max_chunk_overlap(chunk_size)`.

        Raises:
            InvalidChunkParametersException: Its detail lists each broken rule under the
                field it concerns.
        """
        errors = chunk_size_and_overlap_errors(
            chunk_size,
            chunk_overlap,
            size_bounds=(GRAPHRAG_MIN_CHUNK_SIZE, GRAPHRAG_MAX_CHUNK_SIZE),
            overlap_bounds=(GRAPHRAG_MIN_CHUNK_OVERLAP, GRAPHRAG_MAX_CHUNK_OVERLAP),
        )
        if errors:
            raise InvalidChunkParametersException(errors)

    @classmethod
    def validate_merged_chunk_params(cls, index_config, overrides: dict[str, Any]) -> None:
        """Check the stored config merged with `overrides` with `validate_chunk_params`.

        A field missing from `overrides`, or sent as None, keeps its stored value.

        Raises:
            InvalidChunkParametersException: If the merged size or overlap breaks the rule
        """
        merged = {
            field: getattr(index_config, field)
            if overrides.get(field) is None
            else overrides[field]
            for field in ("chunk_size", "chunk_overlap")
        }
        cls.validate_chunk_params(**merged)

    @classmethod
    @transaction.atomic
    def update_index_config(
        cls,
        graph_rag_id: int,
        data: dict[str, Any],
        *,
        user: object | None = None,
    ) -> GraphRag:
        """
        Update index configuration for GraphRag.

        Args:
            graph_rag_id: ID of GraphRag
            user: Acting user, recorded as the collection's last editor if a field changed

        Returns:
            Updated GraphRag instance

        Raises:
            GraphRagNotFoundException: If GraphRag not found
            InvalidGraphRagParametersException: If parameters are invalid
        """
        logger.info("start update index config for data: {}", data)

        # TODO: it is unprotected from system changing index config at indexing.

        rag = cls.get_graph_rag(graph_rag_id)
        if not rag.index_config:
            raise InvalidGraphRagParametersException("GraphRag has no index configuration")
        index_config = rag.index_config

        cls.validate_merged_chunk_params(index_config, data)

        updated_fields = set()
        for field, value in data.items():
            old_value = getattr(index_config, field)
            if value is not None and old_value != value:
                setattr(index_config, field, value)
                updated_fields.add(field)

        if updated_fields:
            index_config.save(update_fields=updated_fields)
            record_collection_edits([rag.base_rag_type.source_collection_id], user)

            completed_documents = rag.graph_rag_documents.filter(
                ~Q(graph_rag_document_id__in=rag.indexing_document_config_ids),
                status=GraphRagDocument.Status.COMPLETED,
            )
            if completed_documents:
                rag.add_outdated_reason(
                    code="index_config_changed",
                    detail="Index config was changed.",
                )
                rag.rag_status = GraphRag.GraphRagStatus.OUTDATED
                rag.save(update_fields={"outdated_reasons", "rag_status"})
                completed_documents.update(status=GraphRagDocument.Status.OUTDATED)

        logger.info("Updated index config for GraphRag(id={})", graph_rag_id)

        return GraphRagService.get_graph_rag(graph_rag_id)

    @staticmethod
    @transaction.atomic
    def remove_documents_from_graph_rag(
        graph_rag_id: int, document_ids: list[int], *, user: object | None = None
    ) -> dict[str, Any]:
        """
        Remove documents from GraphRag.

        Args:
            graph_rag_id: ID of GraphRag
            document_ids: List of document IDs to remove
            user: Acting user, recorded as the collection's last editor if a document was removed

        Returns:
            dict with removal info
        """
        rag = GraphRagService.get_graph_rag(graph_rag_id)
        documents = rag.graph_rag_documents.filter(document_id__in=document_ids)

        found_ids = {d.document_id for d in documents}
        missing_ids = set(document_ids) - found_ids
        if missing_ids:
            message = (
                f"Documents not found or don't belong to GraphRag {rag.graph_rag_id}:"
                f" {sorted(missing_ids)}"
            )
            raise ValidationError(
                {"document_ids": [message]},
                code=GraphRagDocumentNotFoundException.default_code,
            )

        completed_document_deleted = documents.filter(
            status=GraphRagDocument.Status.COMPLETED
        ).exists()
        deleted_document_ids = list(documents.values_list("document_id", flat=True))
        documents.delete()

        GraphRagService.sync_status_after_document_removal(rag, completed_document_deleted)
        if deleted_document_ids:
            record_collection_edits([rag.base_rag_type.source_collection_id], user)

        logger.info(
            "Removed {} documents from GraphRag(id={})",
            len(deleted_document_ids),
            graph_rag_id,
        )

        return {
            "removed_count": len(deleted_document_ids),
            "removed_document_ids": deleted_document_ids,
        }

    @staticmethod
    @transaction.atomic
    def delete_document(
        graph_rag_id: int, document_id: int, *, user: object | None = None
    ) -> dict[str, Any]:
        """
        Remove a single document from GraphRag.

        Args:
            graph_rag_id: ID of GraphRag
            document_id: ID of document to remove
            user: Acting user, recorded as the collection's last editor

        Returns:
            dict with removal info
        """
        rag = GraphRagService.get_graph_rag(graph_rag_id)
        document = rag.graph_rag_documents.filter(document_id=document_id).first()
        if document is None:
            raise GraphRagDocumentNotFoundException(
                f"Document {document_id} is not linked to GraphRag {graph_rag_id}"
            )

        was_completed = document.status == GraphRagDocument.Status.COMPLETED
        document.delete()

        GraphRagService.sync_status_after_document_removal(rag, was_completed)
        record_collection_edits([rag.base_rag_type.source_collection_id], user)

        logger.info(
            "Removed document(id={}) from GraphRag(id={})",
            document_id,
            graph_rag_id,
        )

        return {"graph_rag_id": graph_rag_id, "document_id": document_id}

    @staticmethod
    def mark_documents_content_changed(document_ids: list[int]) -> None:
        """Outdate every indexed document of each graph that had indexed one of these documents.

        A graph cannot drop one document's contribution, so its next run must rebuild it
        from all of its documents, as after an indexed document is deleted. A graph whose
        indexed documents all hold again the content it was built from is no longer
        outdated by the change, and is up to date again when nothing else outdated it.
        """
        status = GraphRagDocument.Status
        rags = GraphRag.objects.filter(
            graph_rag_documents__document_id__in=document_ids,
            graph_rag_documents__status__in=[status.COMPLETED, status.OUTDATED],
        ).distinct()
        code, detail = DOCUMENT_CONTENT_CHANGED_REASON
        for rag in rags:
            indexed_links = rag.graph_rag_documents.filter(
                status__in=[status.COMPLETED, status.OUTDATED]
            ).select_related("document__document_content")
            built_from_current_content = all(
                _holds_indexed_content(link.document, link.indexed_content_hash)
                for link in indexed_links
            )
            if built_from_current_content:
                if code not in rag.outdated_reasons:
                    continue
                rag.outdated_reasons.pop(code)
                if not rag.outdated_reasons:
                    rag.graph_rag_documents.filter(status=status.OUTDATED).update(
                        status=status.COMPLETED
                    )
            else:
                GraphRagService._mark_completed_documents_outdated(rag)
                rag.add_outdated_reason(code, detail)
            rag.update_rag_status()
            rag.save(update_fields=["outdated_reasons", "rag_status"])

    @staticmethod
    def lock_rags_of_documents(document_ids: list[int]) -> None:
        """Lock the graph RAGs that index these documents until the transaction ends.

        knowledge_new claims a run's documents and reads their files under the same row
        lock, so once this returns a run has either recorded its documents and read the
        files or waits for this transaction to finish.
        """
        rag_ids = GraphRagDocument.objects.filter(document_id__in=document_ids).values(
            "graph_rag_id"
        )
        list(
            GraphRag.objects.select_for_update()
            .filter(pk__in=rag_ids)
            .order_by("pk")
            .values_list("pk", flat=True)
        )

    @staticmethod
    def indexing_collection_names(document_ids: list[int]) -> set[str]:
        """Return the names of the collections whose graph RAG is indexing one of these documents now."""
        links = GraphRagDocument.objects.filter(document_id__in=document_ids).select_related(
            "graph_rag__base_rag_type__source_collection"
        )
        return {
            link.graph_rag.base_rag_type.source_collection.collection_name
            for link in links
            if link.graph_rag_document_id in link.graph_rag.indexing_document_config_ids
        }

    @staticmethod
    def sync_status_after_document_removal(rag: GraphRag, indexed_document_deleted: bool) -> None:
        updated_fields = set()
        status = GraphRagDocument.Status
        if indexed_document_deleted:
            # Graph can't excise a single file from the index — treat any indexed
            # deletion as outdating the whole graph.
            rag.graph_rag_documents.filter(status=status.COMPLETED).update(status=status.OUTDATED)
            rag.add_outdated_reason(
                code="indexed_document_deleted",
                detail="Indexed document was deleted.",
            )
            updated_fields.add("outdated_reasons")
        has_outdated = rag.graph_rag_documents.filter(status=status.OUTDATED).exists()
        if not has_outdated and rag.outdated_reasons:
            rag.clear_outdated_reason()
            updated_fields.add("outdated_reasons")
        if rag.update_rag_status():
            updated_fields.add("rag_status")
        if updated_fields:
            rag.save(update_fields=updated_fields)

    @staticmethod
    def get_documents_for_graph_rag(graph_rag_id: int) -> list[DocumentMetadata]:
        """
        Get all documents linked to GraphRag.

        Args:
            graph_rag_id: ID of GraphRag

        Returns:
            List of DocumentMetadata
        """
        graph_rag = GraphRagService.get_graph_rag(graph_rag_id)
        documents = graph_rag.graph_rag_documents.select_related("document").all()
        return list(documents)

    @staticmethod
    @transaction.atomic
    def init_documents_from_collection(
        graph_rag_id: int, *, user: object | None = None
    ) -> dict[str, Any]:
        """
        Re-initialize GraphRag with all documents from collection.
        Adds documents that are not already linked (useful after accidental deletion).

        Args:
            graph_rag_id: ID of GraphRag
            user: Acting user, recorded as the collection's last editor if a document was added

        Returns:
            dict with initialization info
        """
        graph_rag = GraphRagService.get_graph_rag(graph_rag_id)
        collection_id = graph_rag.base_rag_type.source_collection_id

        # Get all documents in collection
        all_documents = DocumentMetadata.objects.filter(source_collection_id=collection_id)

        if not all_documents.exists():
            logger.info(
                f"No documents found in collection {collection_id} for GraphRag {graph_rag_id}"
            )
            return {
                "added_count": 0,
                "already_linked_count": 0,
                "added_documents": [],
            }

        # Get already linked document IDs
        existing_doc_ids = set(
            GraphRagDocument.objects.filter(graph_rag=graph_rag).values_list(
                "document_id", flat=True
            )
        )

        # Filter documents that need to be added
        documents_to_add = all_documents.exclude(document_id__in=existing_doc_ids)

        # Create links for new documents
        added_documents = []
        for document in documents_to_add:
            link = GraphRagDocument.objects.create(graph_rag=graph_rag, document=document)
            added_documents.append(
                {
                    "graph_rag_document_id": link.graph_rag_document_id,
                    "document_id": document.document_id,
                    "file_name": document.file_name,
                }
            )

        logger.info(
            f"Initialized {len(added_documents)} documents for GraphRag {graph_rag_id}. "
            f"Already linked: {len(existing_doc_ids)}"
        )
        if added_documents:
            record_collection_edits([collection_id], user)

        return {
            "added_count": len(added_documents),
            "already_linked_count": len(existing_doc_ids),
            "added_documents": added_documents,
        }

    @staticmethod
    def delete_indexes(graph_rag_ids: list[int]) -> None:
        """Drop the knowledge service's index files of GraphRAGs whose rows are already gone.

        Call it after the deleting transaction commits, so a failure can't bring
        the rows back: a knowledge-service error is logged per id, and that
        index stays behind in storage. Callers wait for these calls, hence the
        short timeout. Once the service is unreachable or times out, the
        remaining ids are logged and not attempted, so a caller waits for one
        timeout rather than one per GraphRAG.
        """
        with KnowledgeClient(timeout=_INDEX_CLEANUP_TIMEOUT_SECONDS) as client:
            for position, graph_rag_id in enumerate(graph_rag_ids):
                try:
                    client.delete(strategy=RAGStrategy.GRAPH, rag_id=graph_rag_id)
                except (ClientNotAvailableError, ClientTimeoutError) as error:
                    logger.warning(
                        "Knowledge service is down, GraphRAG indexes {graph_rag_ids} were not deleted: {error}",
                        graph_rag_ids=graph_rag_ids[position:],
                        error=error,
                    )
                    return
                except ClientError as error:
                    logger.warning(
                        "Could not delete GraphRAG index {graph_rag_id}: {error}",
                        graph_rag_id=graph_rag_id,
                        error=error,
                    )

    @staticmethod
    @transaction.atomic
    def delete_graph_rag(graph_rag_id: int, *, user: object | None = None) -> dict[str, Any]:
        """
        Delete GraphRag and its configurations.

        Args:
            graph_rag_id: ID of GraphRag to delete
            user: Acting user, recorded as the collection's last editor

        Returns:
            dict with deletion info
        """
        graph_rag = GraphRagService.get_graph_rag(graph_rag_id)
        base_rag_type = graph_rag.base_rag_type
        collection_id = base_rag_type.source_collection_id
        index_config = graph_rag.index_config

        # Count documents before deletion
        doc_count = GraphRagDocument.objects.filter(graph_rag=graph_rag).count()

        # Delete index config
        if index_config:
            index_config.delete()

        # Delete base_rag_type (cascades to GraphRag and GraphRagDocument)
        base_rag_type.delete()

        with KnowledgeClient() as client:
            client.delete(strategy=RAGStrategy.GRAPH, rag_id=int(graph_rag_id))

        logger.info(
            f"Deleted GraphRag {graph_rag_id} for collection {collection_id} "
            f"with {doc_count} documents"
        )
        record_collection_edits([collection_id], user)

        return {
            "graph_rag_id": graph_rag_id,
            "collection_id": collection_id,
            "deleted_document_count": doc_count,
        }


def _holds_indexed_content(document, indexed_content_hash: str | None) -> bool:
    """Whether `document` holds the content a graph recorded it was built from."""
    content = document.document_content
    return (
        indexed_content_hash is not None
        and content is not None
        and content.content_hash == indexed_content_hash
    )
