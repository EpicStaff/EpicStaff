"""tables 0300 clamps stored chunk overlaps above half the chunk size to half the size.

Invariants: a naive document config or GraphRAG index config whose overlap is above
`chunk_size // 2` gets exactly `chunk_size // 2`, and what was indexed with the old overlap
is marked OUTDATED the way an API edit marks it. A config at or below half is untouched.
"""

from importlib import import_module

import pytest
from django.db.migrations.loader import MigrationLoader

from tables.models.knowledge_models import (
    GraphRag,
    GraphRagDocument,
    GraphRagIndexConfig,
    NaiveRag,
    NaiveRagDocumentConfig,
    NaiveRagPreviewChunk,
    SourceCollection,
)
from tables.services.knowledge_services.naive_rag_service import NaiveRagService
from tests.import_export_tests.knowledge_builders import (
    bin_row,
    make_config,
    make_document,
    make_graph_rag,
    make_naive_rag,
)

MIGRATION = ("tables", "0300_clamp_chunk_overlap_to_half_size")
clamp_migration = import_module(f"tables.migrations.{MIGRATION[1]}")

Status = NaiveRagDocumentConfig.NaiveRagDocumentStatus

pytestmark = pytest.mark.django_db


@pytest.fixture(scope="module")
def migration_apps():
    return MigrationLoader(None, ignore_no_migrations=True).project_state(MIGRATION).apps


def _run_migration(migration_apps):
    clamp_migration.clamp_chunk_overlaps(migration_apps, None)


@pytest.fixture
def collection_factory(default_org):
    def create(name):
        return SourceCollection.objects.create(collection_name=name, org=default_org)

    return create


def _naive_config(collection_factory, name, *, chunk_size, chunk_overlap, status):
    collection = collection_factory(name)
    document = make_document(collection, f"{name}.txt", b"text")
    naive_rag = make_naive_rag(collection)
    NaiveRag.objects.filter(pk=naive_rag.pk).update(
        rag_status=NaiveRag.NaiveRagStatus.COMPLETED if status == Status.COMPLETED else "new"
    )
    return make_config(
        naive_rag, document, chunk_size=chunk_size, chunk_overlap=chunk_overlap, status=status
    )


@pytest.mark.parametrize(
    ("size_and_overlap", "status", "expected"),
    [
        pytest.param((200, 150), Status.COMPLETED, (200, 100, Status.OUTDATED), id="indexed"),
        pytest.param((201, 101), Status.NEW, (201, 100, Status.NEW), id="odd size, not indexed"),
        pytest.param((200, 199), Status.FAILED, (200, 100, Status.FAILED), id="failed"),
        pytest.param((200, 100), Status.COMPLETED, (200, 100, Status.COMPLETED), id="at half"),
        pytest.param((200, 0), Status.COMPLETED, (200, 0, Status.COMPLETED), id="below half"),
    ],
)
def test_a_naive_document_config_overlap_over_half_is_clamped(
    migration_apps, collection_factory, size_and_overlap, status, expected
):
    chunk_size, chunk_overlap = size_and_overlap
    config = _naive_config(
        collection_factory, "naive", chunk_size=chunk_size, chunk_overlap=chunk_overlap, status=status
    )

    _run_migration(migration_apps)

    config.refresh_from_db()
    assert (config.chunk_size, config.chunk_overlap, config.status) == expected


def test_a_clamped_indexed_config_and_its_rag_are_marked_outdated(
    migration_apps, collection_factory
):
    clamped = _naive_config(
        collection_factory, "clamped", chunk_size=200, chunk_overlap=150, status=Status.COMPLETED
    )
    kept = _naive_config(
        collection_factory, "kept", chunk_size=200, chunk_overlap=100, status=Status.COMPLETED
    )

    _run_migration(migration_apps)

    clamped.refresh_from_db()
    kept.refresh_from_db()
    assert "document_config_changed" in clamped.outdated_reasons
    assert clamped.naive_rag.rag_status == NaiveRag.NaiveRagStatus.OUTDATED
    assert "document_config_changed" in clamped.naive_rag.outdated_reasons
    assert kept.outdated_reasons == {}
    assert kept.naive_rag.rag_status == NaiveRag.NaiveRagStatus.COMPLETED
    assert kept.naive_rag.outdated_reasons == {}


def _add_preview_chunks(config, count):
    return [
        NaiveRagPreviewChunk.objects.create(
            naive_rag_document_config=config, chunk_index=index, text=f"chunk {index}"
        )
        for index in range(1, count + 1)
    ]


def test_a_clamped_configs_previews_are_deleted_so_the_next_index_rechunks(
    migration_apps, collection_factory
):
    # Never indexed, so the indexer would embed these previews, cut with the old overlap.
    clamped = _naive_config(
        collection_factory, "clamped", chunk_size=200, chunk_overlap=150, status=Status.NEW
    )
    kept = _naive_config(
        collection_factory, "kept", chunk_size=200, chunk_overlap=100, status=Status.NEW
    )
    binned_preview, *_ = _add_preview_chunks(clamped, 3)
    bin_row(binned_preview)
    _add_preview_chunks(kept, 2)

    _run_migration(migration_apps)

    assert not NaiveRagPreviewChunk.all_objects.filter(naive_rag_document_config=clamped).exists()
    assert NaiveRagPreviewChunk.all_objects.filter(naive_rag_document_config=kept).count() == 2


def test_a_clamped_config_accepts_an_unrelated_edit(migration_apps, collection_factory):
    # Before the clamp, the stored overlap broke the rule, so every edit was refused.
    config = _naive_config(
        collection_factory, "edited", chunk_size=200, chunk_overlap=150, status=Status.NEW
    )

    _run_migration(migration_apps)
    NaiveRagService.update_document_config(
        config_id=config.naive_rag_document_id,
        naive_rag_id=config.naive_rag_id,
        data={"chunk_strategy": "character"},
    )

    config.refresh_from_db()
    assert (config.chunk_strategy, config.chunk_overlap) == ("character", 100)


def _graph_rag(collection_factory, name, *, chunk_size, chunk_overlap):
    collection = collection_factory(name)
    index_config = GraphRagIndexConfig.objects.create(
        chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )
    graph_rag = make_graph_rag(
        collection, status=GraphRag.GraphRagStatus.COMPLETED, index_config=index_config
    )
    documents = {}
    for file_name, status in (
        ("completed.txt", GraphRagDocument.Status.COMPLETED),
        ("failed.txt", GraphRagDocument.Status.FAILED),
        ("indexing.txt", GraphRagDocument.Status.COMPLETED),
    ):
        documents[file_name] = GraphRagDocument.objects.create(
            graph_rag=graph_rag,
            document=make_document(collection, file_name, b"text"),
            status=status,
        )
    # A document being indexed again is left to the run that indexes it, as an API edit does.
    GraphRag.objects.filter(pk=graph_rag.pk).update(
        indexing_document_config_ids=[documents["indexing.txt"].pk]
    )
    return graph_rag


def _document_statuses(graph_rag):
    return dict(graph_rag.graph_rag_documents.values_list("document__file_name", "status"))


@pytest.mark.parametrize(
    ("size_and_overlap", "stored_overlap"),
    [
        pytest.param((1200, 700), 600, id="over half"),
        pytest.param((1001, 501), 500, id="odd size, one over half"),
    ],
)
def test_a_graph_rag_index_config_overlap_over_half_is_clamped_and_marked(
    migration_apps, collection_factory, size_and_overlap, stored_overlap
):
    chunk_size, chunk_overlap = size_and_overlap
    graph_rag = _graph_rag(
        collection_factory, "graph", chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )

    _run_migration(migration_apps)

    graph_rag.refresh_from_db()
    assert (graph_rag.index_config.chunk_size, graph_rag.index_config.chunk_overlap) == (
        chunk_size,
        stored_overlap,
    )
    assert _document_statuses(graph_rag) == {
        "completed.txt": GraphRagDocument.Status.OUTDATED,
        "failed.txt": GraphRagDocument.Status.FAILED,
        "indexing.txt": GraphRagDocument.Status.COMPLETED,
    }
    assert graph_rag.rag_status == GraphRag.GraphRagStatus.OUTDATED
    assert "index_config_changed" in graph_rag.outdated_reasons


@pytest.mark.parametrize("chunk_overlap", [600, 0], ids=["at half", "below half"])
def test_a_graph_rag_index_config_overlap_at_or_below_half_is_untouched(
    migration_apps, collection_factory, chunk_overlap
):
    graph_rag = _graph_rag(
        collection_factory, "graph", chunk_size=1200, chunk_overlap=chunk_overlap
    )

    _run_migration(migration_apps)

    graph_rag.refresh_from_db()
    assert graph_rag.index_config.chunk_overlap == chunk_overlap
    assert set(_document_statuses(graph_rag).values()) == {
        GraphRagDocument.Status.COMPLETED,
        GraphRagDocument.Status.FAILED,
    }
    assert graph_rag.rag_status == GraphRag.GraphRagStatus.COMPLETED
    assert graph_rag.outdated_reasons == {}
