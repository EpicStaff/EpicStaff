"""tables 0316 marks every graph RAG that already holds index data as indexed.

`indexed_at` tells the client the RAG has an index to show. Invariants: a graph RAG
without it gets its `updated_at` when one of its documents is completed or outdated, or
when one of its documents failed and it has recorded indexing usage. A RAG whose
documents are all new stays null even with usage: that run was cancelled or died before
building, so there is no index. A failed document without usage stays null. An
`indexed_at` already stored is kept.

Failed plus usage counts as indexed on purpose: a first run that failed cannot be told
apart from a failed reindex whose earlier index still serves data, and the client showed
the graph of such a RAG before.
"""

from datetime import UTC, datetime

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = ("tables", "0315_cdt_node_use_default_llm_config")
AFTER = ("tables", "0316_backfill_graph_rag_indexed_at")

UPDATED_AT = datetime(2026, 11, 2, 10, 30, tzinfo=UTC)
EARLIER_INDEX = datetime(2026, 10, 1, 8, 0, tzinfo=UTC)
USAGE = {
    "total": {
        "embedding_tokens": 1200,
        "llm_input_tokens": 3400,
        "llm_output_tokens": 560,
        "cost_usd": 0.02,
    }
}

# case: (document status, indexing_usage, indexed_at before, indexed_at after)
CASES = {
    "completed-document": ("completed", {}, None, UPDATED_AT),
    "outdated-document": ("outdated", {}, None, UPDATED_AT),
    "new-document-without-usage": ("new", {}, None, None),
    "new-document-with-usage": ("new", USAGE, None, None),
    # Deliberate: may be a first run that failed or a failed reindex over a live index.
    "failed-document-with-usage-kept-indexed": ("failed", USAGE, None, UPDATED_AT),
    "failed-document-without-usage": ("failed", {}, None, None),
    "already-indexed": ("completed", {}, EARLIER_INDEX, EARLIER_INDEX),
}


def _migrate(target):
    MigrationExecutor(connection).migrate([target])
    return MigrationExecutor(connection).loader.project_state([target]).apps


@pytest.fixture
def restore_latest_schema():
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_graph_rags_with_index_data_are_marked_indexed(restore_latest_schema):
    before_apps = _migrate(BEFORE)
    organization = before_apps.get_model("rbac", "Organization").objects.create(
        name="Graph RAG indexed_at backfill"
    )
    collection = before_apps.get_model("tables", "SourceCollection").objects.create(
        collection_name="Docs", org=organization
    )
    document = before_apps.get_model("tables", "DocumentMetadata").objects.create(
        source_collection=collection, file_name="doc.txt", file_type="txt", file_size=4
    )
    base_rag_type_model = before_apps.get_model("tables", "BaseRagType")
    graph_rag_model = before_apps.get_model("tables", "GraphRag")
    graph_rag_document_model = before_apps.get_model("tables", "GraphRagDocument")
    graph_rag_ids = {}
    for case, (document_status, usage, indexed_at, _) in CASES.items():
        graph_rag = graph_rag_model.objects.create(
            base_rag_type=base_rag_type_model.objects.create(
                source_collection=collection, rag_type="graph"
            ),
            indexing_usage=usage,
            indexed_at=indexed_at,
        )
        graph_rag_document_model.objects.create(
            graph_rag=graph_rag, document=document, status=document_status
        )
        graph_rag_ids[case] = graph_rag.pk
    graph_rag_model.objects.filter(pk__in=graph_rag_ids.values()).update(updated_at=UPDATED_AT)

    after_apps = _migrate(AFTER)

    stored = after_apps.get_model("tables", "GraphRag").objects.in_bulk(graph_rag_ids.values())
    assert {case: stored[pk].indexed_at for case, pk in graph_rag_ids.items()} == {
        case: expected for case, (*_, expected) in CASES.items()
    }
