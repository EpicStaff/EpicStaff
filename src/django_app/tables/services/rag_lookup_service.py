from collections.abc import Iterable

from django.db.models import Case, F, IntegerField, Value, When

_COLLECTION_FIELD = "base_rag_type__source_collection_id"


class RagLookupService:
    """Finds the most relevant RAG implementation for a source collection."""

    @staticmethod
    def latest_rag(model, collection_id: int, pk_field: str):
        return RagLookupService.latest_rags(model, [collection_id], pk_field).get(collection_id)

    @staticmethod
    def latest_rags(model, collection_ids: Iterable[int], pk_field: str) -> dict:
        """Return the RAG a run searches for each collection, keyed by collection id, in one query.

        The newest completed RAG wins; a collection with none completed falls back to its
        newest RAG of any status. Collections without a RAG of this model are absent.
        """
        rags = (
            model.objects.filter(**{f"{_COLLECTION_FIELD}__in": list(collection_ids)})
            .annotate(
                looked_up_collection_id=F(_COLLECTION_FIELD),
                is_completed=Case(
                    When(rag_status="completed", then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                ),
            )
            .order_by(_COLLECTION_FIELD, "-is_completed", f"-{pk_field}")
            .distinct(_COLLECTION_FIELD)
        )
        return {rag.looked_up_collection_id: rag for rag in rags}
