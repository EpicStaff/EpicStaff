"""Clamp stored chunk overlaps above half the chunk size to half the size.

Earlier releases accepted any overlap below the size; the chunking rule now caps it at
`chunk_size // 2` (`tables.services.knowledge_services.chunking_rules`), and knowledge_new
refuses to index a config past it. Each clamped config is marked the way an API edit of
its chunking settings marks it, so its next indexing run re-chunks with the new overlap:

- naive document config: COMPLETED -> OUTDATED with the `document_config_changed`
  reason, on the config and its RAG, and the RAG OUTDATED. Its preview chunks are
  deleted: the indexer embeds stored previews as they are when the config has never been
  indexed, and these were cut with the old overlap (one over-the-rule preview can hold
  hundreds of times the chunks). Without them the next run chunks with the clamped values.
- GraphRAG index config: its RAG's COMPLETED documents (not being indexed) -> OUTDATED,
  and the RAG OUTDATED with the `index_config_changed` reason.

The logic is inlined, not imported, so the migration keeps working if that code changes.
The reverse is a no-op: the overlaps before the clamp and the deleted previews are not
kept, and the clamped values are valid for the earlier releases too.
"""

from django.db import migrations
from django.db.models import F

_BATCH_SIZE = 1000
_COMPLETED = "completed"
_OUTDATED = "outdated"


def _over_half_size(queryset):
    # Both columns are integers, so PostgreSQL divides without a remainder: chunk_size // 2.
    return queryset.filter(chunk_overlap__gt=F("chunk_size") / 2)


def _clamp_naive_document_configs(apps):
    document_config_model = apps.get_model("tables", "NaiveRagDocumentConfig")
    naive_rag_model = apps.get_model("tables", "NaiveRag")
    preview_chunk_model = apps.get_model("tables", "NaiveRagPreviewChunk")
    reason = ("document_config_changed", "Document config was changed.")

    outdated_rag_ids = set()
    batch = []

    def flush():
        document_config_model.objects.bulk_update(
            batch, ["chunk_overlap", "status", "outdated_reasons"]
        )
        # The migration-state manager is a plain one, so binned previews go too.
        preview_chunk_model.objects.filter(
            naive_rag_document_config_id__in=[config.pk for config in batch]
        ).delete()
        batch.clear()

    configs = _over_half_size(document_config_model.objects.all()).only(
        "naive_rag_id", "chunk_size", "chunk_overlap", "status", "outdated_reasons"
    )
    for config in configs.iterator(chunk_size=_BATCH_SIZE):
        config.chunk_overlap = config.chunk_size // 2
        if config.status == _COMPLETED:
            config.status = _OUTDATED
            config.outdated_reasons.setdefault(*reason)
            outdated_rag_ids.add(config.naive_rag_id)
        batch.append(config)
        if len(batch) >= _BATCH_SIZE:
            flush()
    if batch:
        flush()

    for naive_rag in naive_rag_model.objects.filter(pk__in=outdated_rag_ids):
        naive_rag.outdated_reasons.setdefault(*reason)
        naive_rag.rag_status = _OUTDATED
        naive_rag.save(update_fields=["outdated_reasons", "rag_status"])


def _clamp_graph_rag_index_configs(apps):
    index_config_model = apps.get_model("tables", "GraphRagIndexConfig")
    graph_rag_model = apps.get_model("tables", "GraphRag")
    graph_rag_document_model = apps.get_model("tables", "GraphRagDocument")
    reason = ("index_config_changed", "Index config was changed.")

    over_half = _over_half_size(index_config_model.objects.all())
    clamped_ids = list(over_half.values_list("pk", flat=True))
    if not clamped_ids:
        return
    index_config_model.objects.filter(pk__in=clamped_ids).update(
        chunk_overlap=F("chunk_size") / 2
    )

    for graph_rag in graph_rag_model.objects.filter(index_config_id__in=clamped_ids):
        completed_documents = graph_rag_document_model.objects.filter(
            graph_rag_id=graph_rag.pk, status=_COMPLETED
        ).exclude(graph_rag_document_id__in=graph_rag.indexing_document_config_ids)
        if completed_documents.update(status=_OUTDATED):
            graph_rag.outdated_reasons.setdefault(*reason)
            graph_rag.rag_status = _OUTDATED
            graph_rag.save(update_fields=["outdated_reasons", "rag_status"])


def clamp_chunk_overlaps(apps, schema_editor):
    _clamp_naive_document_configs(apps)
    _clamp_graph_rag_index_configs(apps)


class Migration(migrations.Migration):

    dependencies = [
        ("tables", "0299_alter_secret_name"),
    ]

    operations = [
        migrations.RunPython(clamp_chunk_overlaps, migrations.RunPython.noop),
    ]
