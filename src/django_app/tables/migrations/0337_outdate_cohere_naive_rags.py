"""Mark the naive RAGs indexed with Cohere outdated: their documents were embedded as queries.

knowledge_new used to send Cohere `input_type="search_query"` for documents too, and now
sends `search_document`. The stored vectors still work, only worse, so nothing is deleted:
every indexed document config (COMPLETED or OUTDATED) of such a RAG, and the RAG itself,
becomes OUTDATED with the `embedding_input_type_changed` reason next to the ones it had.
Graph RAGs always embedded their documents as documents.

The reverse is a no-op: which rows were OUTDATED before is not kept, and re-indexing is
harmless in the earlier releases too.
"""

from django.db import migrations

_BATCH_SIZE = 1000
_COMPLETED = "completed"
_OUTDATED = "outdated"
_REASON = (
    "embedding_input_type_changed",
    "Cohere documents are now embedded as documents, not as queries. "
    "Re-index to improve search.",
)


def outdate_cohere_naive_rags(apps, schema_editor):
    document_config_model = apps.get_model("tables", "NaiveRagDocumentConfig")
    naive_rag_model = apps.get_model("tables", "NaiveRag")

    outdated_rag_ids = set()
    batch = []

    def flush():
        document_config_model.objects.bulk_update(batch, ["status", "outdated_reasons"])
        batch.clear()

    configs = document_config_model.objects.filter(
        naive_rag__embedder__model__embedding_provider__name__iexact="cohere",
        status__in=[_COMPLETED, _OUTDATED],
    ).only("naive_rag_id", "status", "outdated_reasons")
    for config in configs.iterator(chunk_size=_BATCH_SIZE):
        config.status = _OUTDATED
        config.outdated_reasons.setdefault(*_REASON)
        outdated_rag_ids.add(config.naive_rag_id)
        batch.append(config)
        if len(batch) >= _BATCH_SIZE:
            flush()
    if batch:
        flush()

    naive_rags = naive_rag_model.objects.filter(pk__in=outdated_rag_ids)
    for naive_rag in naive_rags.only("rag_status", "outdated_reasons"):
        naive_rag.outdated_reasons.setdefault(*_REASON)
        naive_rag.rag_status = _OUTDATED
        naive_rag.save(update_fields=["outdated_reasons", "rag_status"])


class Migration(migrations.Migration):

    dependencies = [
        ("tables", "0336_session_time_to_live_used"),
    ]

    operations = [
        migrations.RunPython(outdate_cohere_naive_rags, migrations.RunPython.noop),
    ]
