"""tables 0337 outdates the naive RAGs indexed with Cohere, whose documents were embedded as queries.

Invariants: every indexed document config of such a RAG, and the RAG itself, becomes OUTDATED
with the `embedding_input_type_changed` reason next to the reasons it already had. Configs
never indexed, other providers' RAGs and Graph RAGs are untouched.
"""

from functools import cache
from importlib import import_module

import pytest
from django.db.migrations.loader import MigrationLoader

from tables.models.knowledge_models import (
    GraphRag,
    GraphRagDocument,
    NaiveRag,
    NaiveRagDocumentConfig,
    SourceCollection,
)
from tests.import_export_tests.knowledge_builders import (
    make_config,
    make_document,
    make_embedder,
    make_graph_rag,
    make_naive_rag,
)

MIGRATION = ("tables", "0337_outdate_cohere_naive_rags")
REASON = "embedding_input_type_changed"
OTHER_REASON = {"document_config_changed": "Document config was changed."}

Status = NaiveRagDocumentConfig.NaiveRagDocumentStatus

pytestmark = pytest.mark.django_db


@cache
def _migration_apps():
    return MigrationLoader(None, ignore_no_migrations=True).project_state(MIGRATION).apps


def _run_migration():
    migration = import_module(f"tables.migrations.{MIGRATION[1]}").Migration
    for operation in migration.operations:
        operation.code(_migration_apps(), None)


@pytest.fixture
def collection(default_org):
    return SourceCollection.objects.create(collection_name="collection", org=default_org)


def _naive_rag(collection, embedder, *, rag_status, documents, outdated_reasons=None):
    """A naive RAG with one document config per `{file name: (status, outdated reasons)}`."""
    naive_rag = make_naive_rag(collection, embedder)
    for file_name, (status, reasons) in documents.items():
        document = make_document(collection, file_name, file_name.encode())
        make_config(naive_rag, document, status=status, outdated_reasons=reasons)
    NaiveRag.objects.filter(pk=naive_rag.pk).update(
        rag_status=rag_status, outdated_reasons=outdated_reasons or {}
    )
    return naive_rag


def _documents(naive_rag):
    return {
        config.document.file_name: (config.status, set(config.outdated_reasons))
        for config in naive_rag.naive_rag_configs.select_related("document")
    }


@pytest.mark.parametrize("provider_name", ["cohere", "Cohere"])
def test_the_indexed_configs_of_a_cohere_rag_and_the_rag_are_outdated(
    collection, default_org, provider_name
):
    naive_rag = _naive_rag(
        collection,
        make_embedder(default_org, provider_name),
        rag_status=NaiveRag.NaiveRagStatus.OUTDATED,
        outdated_reasons=OTHER_REASON,
        documents={
            "completed.txt": (Status.COMPLETED, {}),
            "outdated.txt": (Status.OUTDATED, OTHER_REASON),
            "new.txt": (Status.NEW, {}),
            "failed.txt": (Status.FAILED, {}),
        },
    )

    _run_migration()

    naive_rag.refresh_from_db()
    assert _documents(naive_rag) == {
        "completed.txt": (Status.OUTDATED, {REASON}),
        # Undoing the other reason alone must not make it completed with its old vectors.
        "outdated.txt": (Status.OUTDATED, {REASON, "document_config_changed"}),
        "new.txt": (Status.NEW, set()),
        "failed.txt": (Status.FAILED, set()),
    }
    assert naive_rag.rag_status == NaiveRag.NaiveRagStatus.OUTDATED
    assert set(naive_rag.outdated_reasons) == {REASON, "document_config_changed"}


def test_a_completed_cohere_rag_becomes_outdated(collection, default_org):
    naive_rag = _naive_rag(
        collection,
        make_embedder(default_org, "cohere"),
        rag_status=NaiveRag.NaiveRagStatus.COMPLETED,
        documents={"completed.txt": (Status.COMPLETED, {})},
    )

    _run_migration()

    naive_rag.refresh_from_db()
    assert naive_rag.rag_status == NaiveRag.NaiveRagStatus.OUTDATED
    assert set(naive_rag.outdated_reasons) == {REASON}


@pytest.mark.parametrize(
    ("provider_name", "rag_status", "document_status"),
    [
        pytest.param("openai", "completed", Status.COMPLETED, id="other provider"),
        pytest.param(None, "completed", Status.COMPLETED, id="no embedder"),
        pytest.param("cohere", "failed", Status.FAILED, id="cohere, nothing indexed"),
    ],
)
def test_other_naive_rags_are_untouched(
    collection, default_org, provider_name, rag_status, document_status
):
    naive_rag = _naive_rag(
        collection,
        make_embedder(default_org, provider_name) if provider_name else None,
        rag_status=rag_status,
        documents={"document.txt": (document_status, {})},
    )

    _run_migration()

    naive_rag.refresh_from_db()
    assert _documents(naive_rag) == {"document.txt": (document_status, set())}
    assert (naive_rag.rag_status, naive_rag.outdated_reasons) == (rag_status, {})


def test_a_cohere_graph_rag_is_untouched(collection, default_org):
    graph_rag = make_graph_rag(
        collection,
        status=GraphRag.GraphRagStatus.COMPLETED,
        embedder=make_embedder(default_org, "cohere"),
    )
    document = GraphRagDocument.objects.create(
        graph_rag=graph_rag,
        document=make_document(collection, "document.txt", b"text"),
        status=GraphRagDocument.Status.COMPLETED,
    )

    _run_migration()

    graph_rag.refresh_from_db()
    document.refresh_from_db()
    assert document.status == GraphRagDocument.Status.COMPLETED
    assert graph_rag.rag_status == GraphRag.GraphRagStatus.COMPLETED
    assert graph_rag.outdated_reasons == {}
