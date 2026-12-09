from django.db import migrations
from django.db.models import Exists, F, OuterRef, Q

# GraphRagDocument statuses of a document whose data is in the RAG's index.
INDEXED_DOCUMENT_STATUSES = ("completed", "outdated")
FAILED_DOCUMENT_STATUS = "failed"


def mark_indexed_graph_rags(apps, schema_editor) -> None:
    """Set `indexed_at` to `updated_at` on every graph RAG that already holds index data.

    A RAG holds index data when one of its documents is completed or outdated. A failed
    document with recorded indexing usage counts too: a reindex that failed leaves its
    documents failed while the earlier index still serves data, and statuses cannot tell
    it from a first run that failed, so both are marked. Documents that are all new had
    no index built (a run that is cancelled records usage but keeps their status), so
    usage alone does not mark the RAG. Binned rows are included, so a restored RAG keeps
    its graph; an `indexed_at` already stored is kept.
    """
    graph_rag_model = apps.get_model("tables", "GraphRag")
    graph_rag_document_model = apps.get_model("tables", "GraphRagDocument")

    def has_document_with_status(*statuses: str) -> Exists:
        return Exists(
            graph_rag_document_model._base_manager.filter(
                graph_rag_id=OuterRef("pk"), status__in=statuses
            )
        )

    graph_rag_model._base_manager.filter(
        Q(has_document_with_status(*INDEXED_DOCUMENT_STATUSES))
        | (Q(has_document_with_status(FAILED_DOCUMENT_STATUS)) & ~Q(indexing_usage={})),
        indexed_at__isnull=True,
    ).update(indexed_at=F("updated_at"))


class Migration(migrations.Migration):
    """Mark the graph RAGs that already hold index data as indexed.

    Going back leaves `indexed_at` as it is: the column stays and nothing reads a
    backfilled value differently from one a run wrote.
    """

    dependencies = [
        ("tables", "0315_cdt_node_use_default_llm_config"),
    ]

    operations = [
        migrations.RunPython(mark_indexed_graph_rags, migrations.RunPython.noop),
    ]
