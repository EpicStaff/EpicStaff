from datetime import UTC, datetime

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = ("tables", "0323_clear_email_of_deleted_users_from_session_principals")
AFTER = ("tables", "0324_collapse_timestamp_fields_and_remove_warning_status")

PROCESSED_AT = datetime(2026, 11, 1, 10, 0, tzinfo=UTC)
FAILED_AT = datetime(2026, 11, 2, 14, 30, tzinfo=UTC)

# case: (processed_at before, failed_at before, processed_at after)
CASES = {
    "failed-only-is-backfilled": (None, FAILED_AT, FAILED_AT),
    "completed-only-is-kept": (PROCESSED_AT, None, PROCESSED_AT),
    "failed-after-completed-keeps-the-completed-stamp": (PROCESSED_AT, FAILED_AT, PROCESSED_AT),
    "never-processed-stays-null": (None, None, None),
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
def test_failed_at_is_backfilled_into_processed_at_before_being_dropped(restore_latest_schema):
    before_apps = _migrate(BEFORE)
    organization = before_apps.get_model("rbac", "Organization").objects.create(
        name="NaiveRagDocumentConfig processed_at backfill"
    )
    collection = before_apps.get_model("tables", "SourceCollection").objects.create(
        collection_name="Docs", org=organization
    )
    document = before_apps.get_model("tables", "DocumentMetadata").objects.create(
        source_collection=collection, file_name="doc.txt", file_type="txt", file_size=4
    )
    base_rag_type_model = before_apps.get_model("tables", "BaseRagType")
    naive_rag_model = before_apps.get_model("tables", "NaiveRag")
    config_model = before_apps.get_model("tables", "NaiveRagDocumentConfig")
    naive_rag = naive_rag_model.objects.create(
        base_rag_type=base_rag_type_model.objects.create(
            source_collection=collection, rag_type="naive"
        )
    )
    config_ids: dict[str, int] = {}
    for case, (processed_at, failed_at, _) in CASES.items():
        config = config_model.objects.create(
            naive_rag=naive_rag,
            document=document,
            processed_at=processed_at,
            failed_at=failed_at,
        )
        config_ids[case] = config.pk
        # The uniqueness constraint is one config per (naive_rag, document); recycle the
        # document for the next case without hitting it.
        document = before_apps.get_model("tables", "DocumentMetadata").objects.create(
            source_collection=collection,
            file_name=f"doc-{case}.txt",
            file_type="txt",
            file_size=4,
        )

    after_apps = _migrate(AFTER)

    stored = after_apps.get_model("tables", "NaiveRagDocumentConfig").objects.in_bulk(
        config_ids.values()
    )
    assert {case: stored[pk].processed_at for case, pk in config_ids.items()} == {
        case: expected for case, (*_, expected) in CASES.items()
    }
    # `failed_at` is dropped: it must not survive on the post-migration model.
    assert "failed_at" not in {field.name for field in stored[next(iter(config_ids.values()))]._meta.get_fields()}
