"""tables 0301 replaces the raw indexing errors stored on RAGs and documents.

Invariants: on a naive RAG, a naive RAG document and a graph RAG, a stored text that is
exactly one of the knowledge service's fixed sentences is kept, null stays null, and any
other text (ids, component names, provider responses) becomes the server-error
sentence, soft-deleted rows included. A rerun keeps the server-error
sentence, as it's one of the kept ones.

The forward function runs against the historical models at this migration, as Django
runs it: the models have since moved to another app, and its SQL only reads and writes
`error_message` on tables the move didn't rename.
"""

from importlib import import_module

import pytest
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.utils import timezone
from knowledge.models import (
    BaseRagType,
    DocumentContent,
    DocumentMetadata,
    GraphRag,
    NaiveRag,
    NaiveRagDocumentConfig,
    SourceCollection,
)

MIGRATION = ("tables", "0301_knowledge_error_messages_to_fixed_texts")
migration_module = import_module(f"tables.migrations.{MIGRATION[1]}")

SERVER_ERROR = "Indexing failed because of a server error."

CASES = [
    pytest.param(
        "RAG(id=7) not found.",
        SERVER_ERROR,
        id="raw-text-with-an-id",
    ),
    pytest.param(
        "LiteLLMEmbedder failed to embed text.",
        SERVER_ERROR,
        id="raw-text-with-a-component",
    ),
    pytest.param(
        "GraphRAG indexing failed for RAG(id=3) [ValueError: 429 quota for org-abc]",
        SERVER_ERROR,
        id="raw-provider-response",
    ),
    pytest.param(
        "The csv rows_in_chunk (must be an integer of at least 1) '0' isn't supported.",
        SERVER_ERROR,
        id="templated-sentence-is-not-kept",
    ),
    pytest.param("", SERVER_ERROR, id="empty-text"),
    pytest.param(
        "The text couldn't be split into chunks.",
        "The text couldn't be split into chunks.",
        id="fixed-sentence-kept",
    ),
    pytest.param(
        "Failed to index all documents.",
        "Failed to index all documents.",
        id="all-documents-failed-kept",
    ),
    pytest.param(SERVER_ERROR, SERVER_ERROR, id="server-error-kept"),
    pytest.param(None, None, id="null-stays-null"),
]


@pytest.fixture
def base_rag_type(default_org):
    collection = SourceCollection.objects.create(collection_name="Docs", org=default_org)
    return BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.NAIVE
    )


@pytest.fixture
def document_metadata(base_rag_type):
    return DocumentMetadata.objects.create(
        source_collection=base_rag_type.source_collection,
        document_content=DocumentContent.objects.create(content=b"text"),
        file_name="doc.txt",
        file_type="txt",
        file_size=4,
    )


def _naive_rag(base_rag_type, error_message):
    return NaiveRag.objects.create(base_rag_type=base_rag_type, error_message=error_message)


def _naive_document(base_rag_type, document_metadata, error_message):
    naive_rag = NaiveRag.objects.create(base_rag_type=base_rag_type)
    # Creating a naive RAG gives every document in its collection a config (a signal).
    config = NaiveRagDocumentConfig.objects.get(naive_rag=naive_rag, document=document_metadata)
    NaiveRagDocumentConfig.objects.filter(pk=config.pk).update(error_message=error_message)
    return config


def _graph_rag(base_rag_type, error_message):
    return GraphRag.objects.create(base_rag_type=base_rag_type, error_message=error_message)


def _run_migration():
    historical_apps = MigrationLoader(None, ignore_no_migrations=True).project_state(MIGRATION).apps
    with connection.schema_editor() as schema_editor:
        migration_module.replace_raw_error_messages(historical_apps, schema_editor)


@pytest.mark.django_db
@pytest.mark.parametrize(("stored", "expected"), CASES)
def test_every_knowledge_table_keeps_fixed_sentences_and_replaces_raw_text(
    base_rag_type, document_metadata, stored, expected
):
    rows = [
        _naive_rag(base_rag_type, stored),
        _naive_document(base_rag_type, document_metadata, stored),
        _graph_rag(base_rag_type, stored),
    ]

    _run_migration()

    for row in rows:
        row.refresh_from_db()
        assert row.error_message == expected, type(row).__name__


@pytest.mark.django_db
def test_soft_deleted_rows_are_cleaned_too(base_rag_type):
    rag = _naive_rag(base_rag_type, "RAG(id=7) not found.")
    NaiveRag.objects.filter(pk=rag.pk).update(active=False, soft_deleted_at=timezone.now())
    assert not NaiveRag.objects.filter(pk=rag.pk).exists()

    _run_migration()

    assert NaiveRag.all_objects.get(pk=rag.pk).error_message == SERVER_ERROR
