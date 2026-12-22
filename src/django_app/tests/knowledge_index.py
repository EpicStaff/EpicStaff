"""Give a test RAG the stored index a flow run needs before it searches the RAG.

A run searches a naive RAG only when the RAG has a live embedding with a vector, and a graph
RAG only when `processed_at` is set (and it is neither new nor being indexed); its status alone
does not decide it. These builders store that index the way the knowledge service leaves it.
"""

from django.utils import timezone

from tables.models.knowledge_models import (
    DocumentMetadata,
    GraphRag,
    NaiveRag,
    NaiveRagChunk,
    NaiveRagDocumentConfig,
    NaiveRagEmbedding,
)

_DEFAULT_VECTOR = [0.1, 0.2, 0.3]


def index_naive_rag(
    naive_rag: NaiveRag, *, vector: list[float] | None = _DEFAULT_VECTOR, binned: bool = False
) -> NaiveRagEmbedding:
    """Store one indexed document of the RAG's collection: its config, a chunk and its embedding.

    Args:
        vector: The embedding's vector; None stores an embedding row without one.
        binned: Move the document and everything indexed from it to the recycle bin, the way
            removing the document from the collection leaves them.
    """
    collection = naive_rag.base_rag_type.source_collection
    document = DocumentMetadata.objects.create(
        source_collection=collection, file_name="indexed.txt", file_type="txt", file_size=0
    )
    # Creating a document may already have added a config for every RAG of its collection.
    config, _ = NaiveRagDocumentConfig.objects.update_or_create(
        naive_rag=naive_rag,
        document=document,
        defaults={"status": NaiveRagDocumentConfig.NaiveRagDocumentStatus.COMPLETED},
    )
    chunk = NaiveRagChunk.objects.create(
        naive_rag_document_config=config, chunk_index=0, text="indexed text"
    )
    embedding = NaiveRagEmbedding.objects.create(
        naive_rag_document_config=config, chunk=chunk, vector=vector
    )
    if binned:
        binned_at = timezone.now()
        for row in (embedding, chunk, config, document):
            type(row).all_objects.filter(pk=row.pk).update(active=False, soft_deleted_at=binned_at)
    return embedding


def index_graph_rag(graph_rag: GraphRag) -> GraphRag:
    """Mark the graph RAG as holding a finished index, as a completed graph build leaves it."""
    graph_rag.processed_at = timezone.now()
    GraphRag.objects.filter(pk=graph_rag.pk).update(processed_at=graph_rag.processed_at)
    return graph_rag
