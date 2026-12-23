from collections.abc import Callable

from ai_models.models import EmbeddingConfig, EmbeddingModel
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from tables.exceptions import EmbeddingIndexingInProgressException
from tables.models.knowledge_models import (
    GraphRag,
    GraphRagDocument,
    NaiveRag,
    NaiveRagDocumentConfig,
)

_NAIVE_INDEXED_STATUSES = (
    NaiveRagDocumentConfig.NaiveRagDocumentStatus.COMPLETED,
    NaiveRagDocumentConfig.NaiveRagDocumentStatus.OUTDATED,
)
_GRAPH_INDEXED_STATUSES = (
    GraphRagDocument.Status.COMPLETED,
    GraphRagDocument.Status.OUTDATED,
)
_OUTDATED_REASON_CODE = "changed_embedding_config"
_OUTDATED_REASON_DETAIL = "Embedding config was changed."


class EmbeddingChangeService:
    """Keeps the vectors a RAG stores in step with the embedder it searches with.

    Three changes give a RAG's embedder other vectors: an edit of its config's model or
    `dimensions`, a rename or provider move of the custom model that config uses, and a
    switch of the RAG to a config that produces other vectors. Each outdates the RAGs it
    affects that hold vectors, and is refused while one of them is indexing: the run embeds
    with the old vectors and would mark the RAG completed with them when it finishes.

    Every change locks the RAGs it affects, naive before graph, each in id order, as the
    document edits do. knowledge_new reads the embedder's model when it claims a run's
    documents, under the same row lock, so a change either sees the claim (and is refused)
    or commits before the run reads the model. The run's parameters (`dimensions` among
    them) are not read under that lock: django_app reads them when it requests the run, so
    an edit that commits between the request and the claim is not caught here.
    """

    @classmethod
    def save_config_edit(
        cls, config: EmbeddingConfig, save: Callable[[], None], *, org_id: int
    ) -> None:
        """Save an edit of `config` and outdate the RAGs it gave other vectors.

        Args:
            config: The config being edited; `save` updates it in place.
            save: Saves the edit through the view's write path, with its checks.
            org_id: The caller's organization; a refusal names only its collections.

        Raises:
            EmbeddingIndexingInProgressException: The edit changes the vectors while a RAG
                embedded with the config is indexing. Nothing is saved.
        """
        with transaction.atomic():
            signature_before = config.vector_signature
            save()
            if config.vector_signature != signature_before:
                cls._outdate_rags(Q(embedder=config), visible_org_id=org_id)

    @classmethod
    def save_model_edit(
        cls, model: EmbeddingModel, save: Callable[[], None], *, org_id: int
    ) -> None:
        """Save an edit of a custom `model` and outdate the RAGs of every config on it.

        A config calls its model by name and provider, so a rename or a provider move gives
        every config on the model other vectors, whichever organization owns the config.

        Args:
            model: The model being edited; `save` updates it in place.
            save: Saves the edit through the view's write path, with its checks.
            org_id: The caller's organization; a refusal names only its collections.

        Raises:
            EmbeddingIndexingInProgressException: The edit changes the vectors while a RAG
                embedded with one of the model's configs is indexing. Nothing is saved.
        """
        with transaction.atomic():
            signature_before = model.vector_signature
            save()
            if model.vector_signature != signature_before:
                cls._outdate_rags(Q(embedder__model=model), visible_org_id=org_id)

    @classmethod
    def switch_embedder(
        cls, rag: NaiveRag | GraphRag, embedding_config: EmbeddingConfig
    ) -> NaiveRag | GraphRag:
        """Point `rag` at `embedding_config`, and outdate it when that changes its vectors.

        Call it inside a transaction. A switch to a config that produces the same vectors
        only saves the new embedder, even while the RAG is indexing.

        Returns:
            The RAG as stored after the switch, loaded again under its row lock: use it in
            place of `rag`.

        Raises:
            EmbeddingIndexingInProgressException: The switch changes the vectors while the
                RAG is indexing. Nothing is saved.
        """
        rags = cls._locked_rags(type(rag), Q(pk=rag.pk))
        if not rags:
            raise type(rag).DoesNotExist
        locked_rag = rags[0]
        if locked_rag.embedder is None or not locked_rag.embedder.produces_same_vectors_as(
            embedding_config
        ):
            collection_org_id = locked_rag.base_rag_type.source_collection.org_id
            cls._refuse_if_indexing(rags, visible_org_id=collection_org_id)
            cls._outdate_if_holding_vectors(locked_rag)
        locked_rag.embedder = embedding_config
        locked_rag.save(update_fields=["embedder"])
        return locked_rag

    @classmethod
    def _outdate_rags(cls, embedder_filter: Q, *, visible_org_id: int) -> None:
        rags = [
            *cls._locked_rags(NaiveRag, embedder_filter),
            *cls._locked_rags(GraphRag, embedder_filter),
        ]
        cls._refuse_if_indexing(rags, visible_org_id=visible_org_id)
        for rag in rags:
            cls._outdate_if_holding_vectors(rag)

    @staticmethod
    def _locked_rags(
        rag_model: type[NaiveRag] | type[GraphRag], rag_filter: Q
    ) -> list[NaiveRag] | list[GraphRag]:
        """Lock and load the RAGs matching `rag_filter` in id order, annotated `holds_vectors`."""
        if rag_model is NaiveRag:
            indexed_documents = NaiveRagDocumentConfig.objects.filter(
                naive_rag=OuterRef("pk"), status__in=_NAIVE_INDEXED_STATUSES
            )
        else:
            indexed_documents = GraphRagDocument.objects.filter(
                graph_rag=OuterRef("pk"), status__in=_GRAPH_INDEXED_STATUSES
            )
        return list(
            rag_model.objects.select_for_update(of=("self",))
            .filter(rag_filter)
            .select_related("base_rag_type__source_collection", "embedder")
            .annotate(holds_vectors=Exists(indexed_documents))
            .order_by("pk")
        )

    @staticmethod
    def _refuse_if_indexing(rags: list[NaiveRag | GraphRag], *, visible_org_id: int) -> None:
        """Refuse the change when one of `rags` is indexing.

        A RAG of another organization refuses it too (a config stored before configs were
        org-scoped can use a custom model of the caller's organization), but the refusal
        never names that RAG's collection.
        """
        indexing_collections = [
            rag.base_rag_type.source_collection for rag in rags if rag.indexing_document_config_ids
        ]
        if indexing_collections:
            raise EmbeddingIndexingInProgressException(
                sorted(
                    {
                        collection.collection_name
                        for collection in indexing_collections
                        if collection.org_id == visible_org_id
                    }
                )
            )

    @staticmethod
    def _outdate_if_holding_vectors(rag: NaiveRag | GraphRag) -> None:
        """Mark `rag` and its completed documents outdated, when it holds vectors.

        A RAG that holds none (never indexed, or every document failed) has nothing to
        outdate and is left as it is. Reads the `holds_vectors` annotation of `_locked_rags`.
        """
        if not rag.holds_vectors:
            return
        rag.add_outdated_reason(_OUTDATED_REASON_CODE, _OUTDATED_REASON_DETAIL)
        if isinstance(rag, NaiveRag):
            rag.rag_status = NaiveRag.NaiveRagStatus.OUTDATED
            rag.naive_rag_configs.filter(
                status=NaiveRagDocumentConfig.NaiveRagDocumentStatus.COMPLETED
            ).update(status=NaiveRagDocumentConfig.NaiveRagDocumentStatus.OUTDATED)
        else:
            rag.rag_status = GraphRag.GraphRagStatus.OUTDATED
            rag.graph_rag_documents.filter(status=GraphRagDocument.Status.COMPLETED).update(
                status=GraphRagDocument.Status.OUTDATED
            )
        rag.save(update_fields=["rag_status", "outdated_reasons"])
