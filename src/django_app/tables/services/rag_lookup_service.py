from collections.abc import Iterable
from dataclasses import dataclass

from django.db.models import BooleanField, Case, Exists, F, IntegerField, OuterRef, Q, Value, When
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.models.knowledge_models.naive_rag_models import NaiveRag, NaiveRagEmbedding

_COLLECTION_FIELD = "base_rag_type__source_collection_id"


def _naive_rag_has_usable_index() -> Exists:
    # The knowledge service replaces a document's chunks and embeddings only once that
    # document indexes successfully, in one transaction; a failed, cancelled or running
    # re-index leaves every other document's earlier embeddings in place. Stored
    # embeddings are therefore an index the RAG can be searched in, whatever its status.
    # Binned (soft-deleted) rows do not count: their documents are no longer in the
    # collection.
    return Exists(
        NaiveRagEmbedding.objects.filter(
            naive_rag_document_config__naive_rag=OuterRef("pk"), vector__isnull=False
        )
    )


def _graph_rag_has_usable_index() -> Q:
    # The knowledge service sets `indexed_at` when a graph build finishes. A full rebuild
    # of a graph RAG that has an index builds in its other storage slot and switches only
    # on success, so a full rebuild that fails or is cancelled leaves the searched slot,
    # and `indexed_at`, intact. An update run, which only adds new documents, writes into
    # the searched slot itself. Two states still carry an `indexed_at` without a usable
    # index:
    # - processing: the run may be an update run; Django cannot tell which kind is going;
    # - new: every indexed document was removed, but the graph built from them stays.
    return Q(indexed_at__isnull=False) & ~Q(
        rag_status__in=[GraphRag.GraphRagStatus.PROCESSING, GraphRag.GraphRagStatus.NEW]
    )


# The one rule for "can a run search this RAG": it has an index to search. The status
# alone does not say so, as a RAG whose re-index failed can keep its earlier index.
# A new RAG type adds its condition here (and its descriptor in `rag_registry`).
_USABLE_INDEX_CONDITIONS = {
    NaiveRag: _naive_rag_has_usable_index,
    GraphRag: _graph_rag_has_usable_index,
}


@dataclass(frozen=True)
class RagLookup:
    """The RAGs of a set of collections, split by whether a run searches them.

    Both maps are keyed by collection id; a collection is in at most one of them, and in
    neither when it has no RAG of the looked-up type.
    """

    # The RAG a run searches, per collection: one with a usable index.
    searchable: dict[int, NaiveRag | GraphRag]
    # Per collection without a RAG that has a usable index: the RAG the run skips.
    skipped: dict[int, NaiveRag | GraphRag]


class RagLookupService:
    """Finds the RAG implementation a run searches for a source collection.

    The single owner of the searchability rule, shared by flow runs (task and agent
    node surfaces), the session warnings and the realtime voice surface.
    """

    @staticmethod
    def searchable_rag(model, collection_id: int, pk_field: str):
        """Return the RAG a run searches for the collection, or None when it searches none."""
        return RagLookupService.searchable_rags(model, [collection_id], pk_field).get(collection_id)

    @staticmethod
    def searchable_rags(model, collection_ids: Iterable[int], pk_field: str) -> dict:
        """Return the RAG a run searches for each collection, keyed by collection id.

        A collection without a RAG of this model that has a usable index is absent.
        """
        return RagLookupService.lookup_rags(model, collection_ids, pk_field).searchable

    @staticmethod
    def lookup_rags(model, collection_ids: Iterable[int], pk_field: str) -> RagLookup:
        """Resolve, in one query, which RAG of each collection a run searches or skips.

        RAGs with a usable index rank first; among equals a completed RAG wins, then the
        newest. The top RAG of a collection is therefore skipped only when no RAG of the
        collection has a usable index.
        """
        rags = (
            model.objects.filter(**{f"{_COLLECTION_FIELD}__in": list(collection_ids)})
            .annotate(
                looked_up_collection_id=F(_COLLECTION_FIELD),
                has_usable_index=Case(
                    When(_USABLE_INDEX_CONDITIONS[model](), then=Value(True)),
                    default=Value(False),
                    output_field=BooleanField(),
                ),
                is_completed=Case(
                    When(rag_status=NaiveRag.NaiveRagStatus.COMPLETED, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                ),
            )
            .order_by(_COLLECTION_FIELD, "-has_usable_index", "-is_completed", f"-{pk_field}")
            .distinct(_COLLECTION_FIELD)
        )

        searchable = {}
        skipped = {}
        for rag in rags:
            target = searchable if rag.has_usable_index else skipped
            target[rag.looked_up_collection_id] = rag
        return RagLookup(searchable=searchable, skipped=skipped)
