"""The knowledge models move from tables to the knowledge app without touching a row.

knowledge 0001, tables 0337 and the matching agents migration change migration state only:
the tables keep their names, so every id and every foreign key stays as it is. knowledge 0002
relabels the content types in place, so last-edit records and the recycle bin's "Deleted by"
line, which point at a content type id, still find their rows. Migrating back reverses the
relabel.
"""

from datetime import UTC, datetime

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from tables.services.recycle_bin.authorship import (
    DELETED_BY_LABEL,
    BinEntryAuthorship,
    authorship_details,
)

BEFORE = [
    ("tables", "0336_session_time_to_live_used"),
    ("knowledge", None),
]
MOVE_CONTENT_TYPES = ("knowledge", "0002_move_content_types_from_tables")
EDITED_AT = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
BINNED_AT = datetime(2026, 6, 7, 8, 9, 10, tzinfo=UTC)

MOVED_MODEL_NAMES = (
    "sourcecollection",
    "documentcontent",
    "documentmetadata",
    "baseragtype",
    "graphrag",
    "graphragdocument",
    "graphragindexconfig",
    "naiverag",
    "naiveragdocumentconfig",
    "naiveragchunk",
    "naiveragembedding",
    "naiveragpreviewchunk",
)

KNOWLEDGE_TABLE_NAMES = {
    "graph_rag",
    "graph_rag_document",
    "graph_rag_index_config",
    "tables_sourcecollection",
    "tables_documentcontent",
    "tables_documentmetadata",
    "tables_baseragtype",
    "tables_naiverag",
    "tables_naiveragdocumentconfig",
    "tables_naiveragchunk",
    "tables_naiveragembedding",
    "tables_naiveragpreviewchunk",
}


def _applied_state_apps():
    """The model state of exactly the migrations now applied, in every app."""
    loader = MigrationExecutor(connection).loader
    applied = [key for key in loader.applied_migrations if key in loader.graph.nodes]
    return loader.project_state(applied).apps


def _assert_move_migration_exists():
    graph_nodes = MigrationExecutor(connection).loader.graph.nodes
    assert MOVE_CONTENT_TYPES in graph_nodes, "the knowledge app's content-type move is missing"


def _migrate_before():
    MigrationExecutor(connection).migrate(BEFORE)
    return _applied_state_apps()


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _existing_tables() -> set[str]:
    with connection.cursor() as cursor:
        return set(connection.introspection.table_names(cursor))


def _seed(old_apps) -> dict:
    def model(name):
        return old_apps.get_model("tables", name)._base_manager

    organization = old_apps.get_model("rbac", "Organization")._base_manager.create(name="Knowledge move")
    editor = old_apps.get_model("tables", "User")._base_manager.create(
        email="knowledge-editor@migration.test", password="!"
    )
    collection = model("SourceCollection").create(org=organization, collection_name="Move collection")
    content = model("DocumentContent").create(object_key="knowledge/move/manual.pdf", content_hash="a" * 64)
    document = model("DocumentMetadata").create(
        file_name="manual.pdf",
        file_type="pdf",
        file_size=2048,
        source_collection=collection,
        document_content=content,
    )
    rag_type = model("BaseRagType").create(rag_type="naive", source_collection=collection)
    naive_rag = model("NaiveRag").create(base_rag_type=rag_type)
    # Binned the way a collection delete leaves it.
    binned_collection = model("SourceCollection").create(
        org=organization,
        collection_name="Binned collection",
        active=False,
        soft_deleted_at=BINNED_AT,
    )

    content_type_model = old_apps.get_model("contenttypes", "ContentType")._base_manager
    content_type_ids = {
        model_name: content_type_model.get_or_create(app_label="tables", model=model_name)[0].pk
        for model_name in MOVED_MODEL_NAMES
    }
    last_edit_model = old_apps.get_model("rbac", "ResourceLastEdit")._base_manager
    last_edit_model.create(
        content_type_id=content_type_ids["sourcecollection"],
        object_id=collection.pk,
        edited_by=editor,
        edited_at=EDITED_AT,
    )
    # The deletion record the bin reads its "Deleted by" line from.
    last_edit_model.create(
        content_type_id=content_type_ids["sourcecollection"],
        object_id=binned_collection.pk,
        edited_by=editor,
        edited_at=BINNED_AT,
    )
    return {
        "organization": organization.pk,
        "editor": editor.pk,
        "collection": collection.pk,
        "content": content.pk,
        "document": document.pk,
        "rag_type": rag_type.pk,
        "naive_rag": naive_rag.pk,
        "binned_collection": binned_collection.pk,
        "content_type_ids": content_type_ids,
    }


def _content_types(state_apps) -> dict[str, list[tuple[int, str]]]:
    rows = state_apps.get_model("contenttypes", "ContentType")._base_manager.filter(
        model__in=MOVED_MODEL_NAMES
    )
    return {
        model_name: list(rows.filter(model=model_name).values_list("pk", "app_label"))
        for model_name in MOVED_MODEL_NAMES
    }


@pytest.mark.django_db(transaction=True)
def test_knowledge_models_keep_their_tables_rows_and_content_types_across_the_move():
    try:
        _assert_move_migration_exists()

        seeded = _seed(_migrate_before())

        _migrate_to_leaves()
        ContentType.objects.clear_cache()

        assert KNOWLEDGE_TABLE_NAMES <= _existing_tables()
        assert _content_types(_applied_state_apps()) == {
            model_name: [(content_type_id, "knowledge")]
            for model_name, content_type_id in seeded["content_type_ids"].items()
        }

        from knowledge.models import DocumentMetadata, NaiveRag, SourceCollection

        collection = SourceCollection.objects.get(pk=seeded["collection"])
        assert (collection.org_id, collection.collection_name) == (seeded["organization"], "Move collection")
        document = DocumentMetadata.objects.get(pk=seeded["document"])
        assert (document.source_collection_id, document.document_content_id, document.file_name) == (
            seeded["collection"],
            seeded["content"],
            "manual.pdf",
        )
        naive_rag = NaiveRag.objects.get(pk=seeded["naive_rag"])
        assert (naive_rag.base_rag_type_id, naive_rag.base_rag_type.source_collection_id) == (
            seeded["rag_type"],
            seeded["collection"],
        )

        last_edit = collection.last_edits.get()
        assert (last_edit.edited_by_id, last_edit.edited_at) == (seeded["editor"], EDITED_AT)

        # Still in the bin, not among the live collections.
        assert not SourceCollection.objects.filter(pk=seeded["binned_collection"]).exists()
        details = authorship_details(
            SourceCollection,
            {seeded["binned_collection"]: BinEntryAuthorship(author_id=None, deleted_at=BINNED_AT)},
            None,
        )
        deleted_by = next(
            line for line in details[seeded["binned_collection"]] if line.label == DELETED_BY_LABEL
        )
        assert deleted_by.value["id"] == seeded["editor"]

        reverted_apps = _migrate_before()
        assert KNOWLEDGE_TABLE_NAMES <= _existing_tables()
        assert _content_types(reverted_apps) == {
            model_name: [(content_type_id, "tables")]
            for model_name, content_type_id in seeded["content_type_ids"].items()
        }
        assert (
            reverted_apps.get_model("tables", "SourceCollection")
            ._base_manager.filter(pk=seeded["collection"])
            .exists()
        )
    finally:
        ContentType.objects.clear_cache()
        _migrate_to_leaves()


@pytest.mark.django_db(transaction=True)
def test_an_empty_knowledge_content_type_gives_way_to_the_existing_tables_row():
    """A migrate that stopped before the relabel can leave post_migrate's empty row behind."""
    try:
        _assert_move_migration_exists()

        old_apps = _migrate_before()
        content_type_model = old_apps.get_model("contenttypes", "ContentType")._base_manager
        old_content_type_id = content_type_model.get_or_create(
            app_label="tables", model="sourcecollection"
        )[0].pk
        empty_content_type_id = content_type_model.create(app_label="knowledge", model="sourcecollection").pk

        _migrate_to_leaves()
        ContentType.objects.clear_cache()

        rows = _applied_state_apps().get_model("contenttypes", "ContentType")._base_manager
        assert list(rows.filter(model="sourcecollection").values_list("pk", "app_label")) == [
            (old_content_type_id, "knowledge")
        ]
        assert not rows.filter(pk=empty_content_type_id).exists()
    finally:
        ContentType.objects.clear_cache()
        _migrate_to_leaves()


DUPLICATE_EDITED_AT = datetime(2026, 8, 9, 10, 11, 12, tzinfo=UTC)
ONLY_UNDER_DUPLICATE_EDIT_ID = 9101
ONLY_UNDER_DUPLICATE_OWNED_ID = 9102
UNDER_BOTH_EDIT_ID = 9103


def _references(state_apps, content_type_id) -> dict[str, list]:
    last_edits = state_apps.get_model("rbac", "ResourceLastEdit")._base_manager.filter(
        content_type_id=content_type_id
    )
    owned = state_apps.get_model("plugins", "PluginOwnedResource")._base_manager.filter(
        content_type_id=content_type_id
    )
    return {
        "last_edits": sorted(last_edits.values_list("object_id", "edited_at")),
        "owned": sorted(owned.values_list("object_id", flat=True)),
    }


def _seed_duplicate_with_references(state_apps, kept_label: str, duplicate_label: str) -> int:
    """Give a duplicate content type a last edit, a plugin-owned row and a colliding last edit."""
    content_type_model = state_apps.get_model("contenttypes", "ContentType")._base_manager
    kept_id = content_type_model.get_or_create(app_label=kept_label, model="sourcecollection")[0].pk
    duplicate_id = content_type_model.create(app_label=duplicate_label, model="sourcecollection").pk
    organization = state_apps.get_model("rbac", "Organization")._base_manager.create(
        name=f"Duplicate content type {duplicate_label}"
    )
    last_edit_model = state_apps.get_model("rbac", "ResourceLastEdit")._base_manager
    last_edit_model.create(
        content_type_id=kept_id, object_id=UNDER_BOTH_EDIT_ID, edited_by=None, edited_at=EDITED_AT
    )
    last_edit_model.create(
        content_type_id=duplicate_id,
        object_id=UNDER_BOTH_EDIT_ID,
        edited_by=None,
        edited_at=DUPLICATE_EDITED_AT,
    )
    last_edit_model.create(
        content_type_id=duplicate_id,
        object_id=ONLY_UNDER_DUPLICATE_EDIT_ID,
        edited_by=None,
        edited_at=DUPLICATE_EDITED_AT,
    )
    state_apps.get_model("plugins", "PluginOwnedResource")._base_manager.create(
        org=organization,
        plugin_identifier="duplicate-ct",
        content_type_id=duplicate_id,
        object_id=ONLY_UNDER_DUPLICATE_OWNED_ID,
    )
    return kept_id


# The duplicate's references move onto the kept row; the one whose object already has a
# reference under the kept row goes with the duplicate, and the kept record stays as it was.
REFERENCES_AFTER_MERGE = {
    "last_edits": [
        (ONLY_UNDER_DUPLICATE_EDIT_ID, DUPLICATE_EDITED_AT),
        (UNDER_BOTH_EDIT_ID, EDITED_AT),
    ],
    "owned": [ONLY_UNDER_DUPLICATE_OWNED_ID],
}


@pytest.mark.django_db(transaction=True)
def test_a_duplicate_content_types_references_move_onto_the_kept_row_in_both_directions():
    """Records created against post_migrate's duplicate row survive the relabel instead of cascading away."""
    try:
        _assert_move_migration_exists()

        kept_id = _seed_duplicate_with_references(
            _migrate_before(), kept_label="tables", duplicate_label="knowledge"
        )

        _migrate_to_leaves()
        ContentType.objects.clear_cache()

        migrated_apps = _applied_state_apps()
        rows = migrated_apps.get_model("contenttypes", "ContentType")._base_manager
        assert list(rows.filter(model="sourcecollection").values_list("pk", "app_label")) == [
            (kept_id, "knowledge")
        ]
        assert _references(migrated_apps, kept_id) == REFERENCES_AFTER_MERGE

        # Migrating back with a duplicate under the old label merges the same way.
        migrated_apps.get_model("rbac", "ResourceLastEdit")._base_manager.all().delete()
        migrated_apps.get_model("plugins", "PluginOwnedResource")._base_manager.all().delete()
        kept_id = _seed_duplicate_with_references(
            migrated_apps, kept_label="knowledge", duplicate_label="tables"
        )

        reverted_apps = _migrate_before()
        ContentType.objects.clear_cache()

        rows = reverted_apps.get_model("contenttypes", "ContentType")._base_manager
        assert list(rows.filter(model="sourcecollection").values_list("pk", "app_label")) == [
            (kept_id, "tables")
        ]
        assert _references(reverted_apps, kept_id) == REFERENCES_AFTER_MERGE
    finally:
        ContentType.objects.clear_cache()
        _migrate_to_leaves()
