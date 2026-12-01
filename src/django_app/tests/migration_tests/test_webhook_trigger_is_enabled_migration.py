"""tables 0303 makes every existing trigger, live or binned, Online; it reverses."""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [("tables", "0302_webhook_trigger_allowed_senders")]
AFTER = [("tables", "0303_webhook_trigger_is_enabled")]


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
def test_existing_triggers_live_and_binned_are_online_and_the_migration_reverses():
    try:
        old_apps = _migrate(BEFORE)
        organization_model = old_apps.get_model("rbac", "Organization")
        org = organization_model._base_manager.create(name="is-enabled-migration")
        trigger_model = old_apps.get_model("tables", "WebhookTrigger")
        trigger_model._base_manager.create(org=org, path="orders")
        trigger_model._base_manager.create(
            org=org, path="refunds", active=False, soft_deleted_at=timezone.now()
        )

        new_apps = _migrate(AFTER)

        new_trigger_model = new_apps.get_model("tables", "WebhookTrigger")
        rows = sorted(new_trigger_model._base_manager.values_list("path", "active", "is_enabled"))
        assert rows == [("orders", True, True), ("refunds", False, True)]

        _migrate(BEFORE)

        assert "is_enabled" not in _columns("tables_webhooktrigger")
    finally:
        _migrate_to_leaves()
