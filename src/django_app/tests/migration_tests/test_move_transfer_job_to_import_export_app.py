"""TransferJob moves from tables to the import_export app without touching a row.

import_export 0001 and tables 0339 change migration state only: the table keeps its name,
so every job, its archive key and its expiry stay as they are. import_export 0002 relabels
the content type in place, so the permission rows and generic references that point at
its id still find it. Migrating back reverses the relabel.
"""

from datetime import UTC, datetime

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [
    ("tables", "0338_move_knowledge_models_to_knowledge_app"),
    ("import_export", None),
]
MOVE_CONTENT_TYPES = ("import_export", "0002_move_content_types_from_tables")
EXPIRES_AT = datetime(2026, 7, 8, 9, 10, 11, tzinfo=UTC)
TRANSFER_JOB_TABLE = "tables_transferjob"


def _applied_state_apps():
    """The model state of exactly the migrations now applied, in every app."""
    loader = MigrationExecutor(connection).loader
    applied = [key for key in loader.applied_migrations if key in loader.graph.nodes]
    return loader.project_state(applied).apps


def _assert_move_migration_exists():
    graph_nodes = MigrationExecutor(connection).loader.graph.nodes
    assert MOVE_CONTENT_TYPES in graph_nodes, "the import_export app's content-type move is missing"


def _migrate_before():
    MigrationExecutor(connection).migrate(BEFORE)
    return _applied_state_apps()


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _existing_tables() -> set[str]:
    with connection.cursor() as cursor:
        return set(connection.introspection.table_names(cursor))


def _transfer_job_content_types(state_apps) -> list[tuple[int, str]]:
    rows = state_apps.get_model("contenttypes", "ContentType")._base_manager
    return list(rows.filter(model="transferjob").values_list("pk", "app_label"))


def _seed(old_apps) -> dict:
    organization = old_apps.get_model("rbac", "Organization")._base_manager.create(name="Transfer move")
    creator = old_apps.get_model("tables", "User")._base_manager.create(
        email="transfer-creator@migration.test", password="!"
    )
    job = old_apps.get_model("tables", "TransferJob")._base_manager.create(
        org=organization,
        created_by=creator,
        kind="export",
        main_entity="Flow",
        status="completed",
        display_name="Support flow",
        request={"ids": [7], "include_knowledge": False},
        archive_key="system/transfers/move/flow_support.zip",
        file_name="flow_support.zip",
        expires_at=EXPIRES_AT,
    )
    content_type_id = (
        old_apps.get_model("contenttypes", "ContentType")
        ._base_manager.get_or_create(app_label="tables", model="transferjob")[0]
        .pk
    )
    return {
        "organization": organization.pk,
        "creator": creator.pk,
        "job": job.pk,
        "content_type_id": content_type_id,
    }


@pytest.mark.django_db(transaction=True)
def test_transfer_job_keeps_its_table_rows_and_content_type_across_the_move():
    try:
        _assert_move_migration_exists()

        seeded = _seed(_migrate_before())

        _migrate_to_leaves()
        ContentType.objects.clear_cache()

        assert TRANSFER_JOB_TABLE in _existing_tables()
        assert _transfer_job_content_types(_applied_state_apps()) == [
            (seeded["content_type_id"], "import_export")
        ]

        from import_export.models import TransferJob

        job = TransferJob.objects.get(pk=seeded["job"])
        assert (
            job.org_id,
            job.created_by_id,
            job.kind,
            job.main_entity,
            job.status,
            job.archive_key,
            job.expires_at,
        ) == (
            seeded["organization"],
            seeded["creator"],
            "export",
            "Flow",
            "completed",
            "system/transfers/move/flow_support.zip",
            EXPIRES_AT,
        )
        assert ContentType.objects.get_for_model(TransferJob).pk == seeded["content_type_id"]

        reverted_apps = _migrate_before()
        assert TRANSFER_JOB_TABLE in _existing_tables()
        assert _transfer_job_content_types(reverted_apps) == [(seeded["content_type_id"], "tables")]
        assert (
            reverted_apps.get_model("tables", "TransferJob")
            ._base_manager.filter(pk=seeded["job"])
            .exists()
        )
    finally:
        ContentType.objects.clear_cache()
        _migrate_to_leaves()


@pytest.mark.django_db(transaction=True)
def test_an_empty_import_export_content_type_gives_way_to_the_existing_tables_row():
    """A migrate that stopped before the relabel can leave post_migrate's empty row behind."""
    try:
        _assert_move_migration_exists()

        old_apps = _migrate_before()
        content_type_model = old_apps.get_model("contenttypes", "ContentType")._base_manager
        old_content_type_id = content_type_model.get_or_create(app_label="tables", model="transferjob")[
            0
        ].pk
        empty_content_type_id = content_type_model.create(app_label="import_export", model="transferjob").pk

        _migrate_to_leaves()
        ContentType.objects.clear_cache()

        assert _transfer_job_content_types(_applied_state_apps()) == [
            (old_content_type_id, "import_export")
        ]
        rows = _applied_state_apps().get_model("contenttypes", "ContentType")._base_manager
        assert not rows.filter(pk=empty_content_type_id).exists()
    finally:
        ContentType.objects.clear_cache()
        _migrate_to_leaves()


KEPT_EDITED_AT = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
DUPLICATE_EDITED_AT = datetime(2026, 8, 9, 10, 11, 12, tzinfo=UTC)
ONLY_UNDER_DUPLICATE_EDIT_ID = 9201
ONLY_UNDER_DUPLICATE_OWNED_ID = 9202
UNDER_BOTH_EDIT_ID = 9203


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
    kept_id = content_type_model.get_or_create(app_label=kept_label, model="transferjob")[0].pk
    duplicate_id = content_type_model.create(app_label=duplicate_label, model="transferjob").pk
    organization = state_apps.get_model("rbac", "Organization")._base_manager.create(
        name=f"Duplicate content type {duplicate_label}"
    )
    last_edit_model = state_apps.get_model("rbac", "ResourceLastEdit")._base_manager
    last_edit_model.create(
        content_type_id=kept_id, object_id=UNDER_BOTH_EDIT_ID, edited_by=None, edited_at=KEPT_EDITED_AT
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
        (UNDER_BOTH_EDIT_ID, KEPT_EDITED_AT),
    ],
    "owned": [ONLY_UNDER_DUPLICATE_OWNED_ID],
}


@pytest.mark.django_db(transaction=True)
def test_a_duplicate_content_types_references_move_onto_the_kept_row_in_both_directions():
    """Records created against post_migrate's duplicate row survive the relabel instead of cascading away."""
    try:
        _assert_move_migration_exists()

        kept_id = _seed_duplicate_with_references(
            _migrate_before(), kept_label="tables", duplicate_label="import_export"
        )

        _migrate_to_leaves()
        ContentType.objects.clear_cache()

        migrated_apps = _applied_state_apps()
        assert _transfer_job_content_types(migrated_apps) == [(kept_id, "import_export")]
        assert _references(migrated_apps, kept_id) == REFERENCES_AFTER_MERGE

        # Migrating back with a duplicate under the old label merges the same way.
        migrated_apps.get_model("rbac", "ResourceLastEdit")._base_manager.all().delete()
        migrated_apps.get_model("plugins", "PluginOwnedResource")._base_manager.all().delete()
        kept_id = _seed_duplicate_with_references(
            migrated_apps, kept_label="import_export", duplicate_label="tables"
        )

        reverted_apps = _migrate_before()
        ContentType.objects.clear_cache()

        assert _transfer_job_content_types(reverted_apps) == [(kept_id, "tables")]
        assert _references(reverted_apps, kept_id) == REFERENCES_AFTER_MERGE
    finally:
        ContentType.objects.clear_cache()
        _migrate_to_leaves()
