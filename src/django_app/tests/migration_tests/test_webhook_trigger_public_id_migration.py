"""tables 0304 gives every existing trigger its own public id and keeps its old webhook URL.
It reverses, unless two organizations hold a live trigger on one path."""

import pytest
from django.db import connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [("tables", "0303_direct_webhook_config")]
AFTER = [("tables", "0304_webhook_trigger_public_id")]


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _columns(table: str) -> set[str]:
    with connection.cursor() as cursor:
        return {
            column.name for column in connection.introspection.get_table_description(cursor, table)
        }


@pytest.mark.django_db(transaction=True)
def test_existing_triggers_live_and_binned_get_distinct_ids_and_keep_the_old_url():
    try:
        old_apps = _migrate(BEFORE)
        organization_model = old_apps.get_model("rbac", "Organization")
        first_org = organization_model._base_manager.create(name="public-id-migration-first")
        second_org = organization_model._base_manager.create(name="public-id-migration-second")
        trigger_model = old_apps.get_model("tables", "WebhookTrigger")
        trigger_model._base_manager.create(org=first_org, path="orders")
        # Paths were unique among live triggers only: a binned one may share a live path.
        trigger_model._base_manager.create(
            org=second_org, path="orders", active=False, soft_deleted_at=timezone.now()
        )
        trigger_model._base_manager.create(org=second_org, path="invoices")

        new_apps = _migrate(AFTER)

        new_trigger_model = new_apps.get_model("tables", "WebhookTrigger")
        rows = list(
            new_trigger_model._base_manager.values_list(
                "org_id", "path", "legacy_path_route", "public_id"
            )
        )
        assert sorted(row[:3] for row in rows) == sorted(
            [
                (first_org.pk, "orders", True),
                (second_org.pk, "orders", True),
                (second_org.pk, "invoices", True),
            ]
        )
        public_ids = [row[3] for row in rows]
        assert None not in public_ids
        assert len(set(public_ids)) == len(rows)

        _migrate(BEFORE)

        columns = _columns("tables_webhooktrigger")
        assert "public_id" not in columns
        assert "legacy_path_route" not in columns
    finally:
        _migrate_to_leaves()


@pytest.mark.django_db(transaction=True)
def test_reversing_is_refused_naming_the_shared_paths_while_two_organizations_share_a_live_path():
    try:
        new_apps = _migrate(AFTER)
        organization_model = new_apps.get_model("rbac", "Organization")
        first_org = organization_model._base_manager.create(name="public-id-reverse-first")
        second_org = organization_model._base_manager.create(name="public-id-reverse-second")
        trigger_model = new_apps.get_model("tables", "WebhookTrigger")
        for org in (first_org, second_org):
            trigger_model._base_manager.create(org=org, path="orders")
            trigger_model._base_manager.create(org=org, path="invoices")
        trigger_model._base_manager.create(org=first_org, path="refunds")

        with pytest.raises(IrreversibleError, match=r": invoices, orders\."):
            _migrate(BEFORE)

        columns = _columns("tables_webhooktrigger")
        assert {"public_id", "legacy_path_route"} <= columns
    finally:
        _migrate_to_leaves()
