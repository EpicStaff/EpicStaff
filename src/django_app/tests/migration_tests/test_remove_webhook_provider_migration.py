"""tables 0309 drops the webhook provider: every trigger survives it unchanged.

The migration converts no data, so what it must not touch is the trigger itself: its
path, public id, Online switch, recycle-bin state and auth. Going back restores the empty
column and tables, not what they held.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [("tables", "0308_knowledge_node_continue_on_search_error")]
AFTER = [("tables", "0309_remove_webhook_provider")]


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


def _trigger_state(apps) -> dict[str, tuple]:
    """Path -> (public_id, is_enabled, active, auth kind, auth secret id) of every trigger."""
    trigger_model = apps.get_model("tables", "WebhookTrigger")
    auth_model = apps.get_model("tables", "WebhookTriggerAuth")
    auth_by_trigger = {
        trigger_id: (kind, secret_id)
        for trigger_id, kind, secret_id in auth_model._base_manager.values_list(
            "trigger_id", "kind", "secret_id"
        )
    }
    return {
        path: (public_id, is_enabled, active, *auth_by_trigger.get(trigger_id, (None, None)))
        for trigger_id, path, public_id, is_enabled, active in (
            trigger_model._base_manager.values_list(
                "id", "path", "public_id", "is_enabled", "active"
            )
        )
    }


@pytest.mark.django_db(transaction=True)
def test_ngrok_direct_unconfigured_and_binned_triggers_keep_everything_but_the_provider():
    try:
        old_apps = _migrate(BEFORE)
        org = old_apps.get_model("rbac", "Organization")._base_manager.create(
            name="remove-provider-migration"
        )
        secret_model = old_apps.get_model("tables", "Secret")
        trigger_model = old_apps.get_model("tables", "WebhookTrigger")
        auth_model = old_apps.get_model("tables", "WebhookTriggerAuth")
        ngrok_config_model = old_apps.get_model("tables", "NgrokWebhookConfig")
        direct_config_model = old_apps.get_model("tables", "DirectWebhookConfig")

        def secret(name):
            return secret_model._base_manager.create(org=org, name=name, value="encrypted")

        ngrok_token = secret("NGROK_TOKEN")

        ngrok_trigger = trigger_model._base_manager.create(
            org=org, path="via-ngrok", provider_type="ngrok"
        )
        ngrok_config_model._base_manager.create(
            trigger=ngrok_trigger,
            name="tunnel",
            auth_token_secret=ngrok_token,
            domain="orders.ngrok.app",
            region="eu",
        )
        auth_model._base_manager.create(
            trigger=ngrok_trigger, kind="webhook", secret=secret("NGROK_TRIGGER_KEY")
        )

        direct_trigger = trigger_model._base_manager.create(
            org=org, path="via-direct", provider_type="direct", is_enabled=False
        )
        direct_config_model._base_manager.create(trigger=direct_trigger)
        auth_model._base_manager.create(
            trigger=direct_trigger, kind="telegram", secret=secret("TELEGRAM_KEY")
        )

        unconfigured_trigger = trigger_model._base_manager.create(org=org, path="no-provider")
        auth_model._base_manager.create(trigger=unconfigured_trigger, kind="twilio")

        binned_at = timezone.now()
        binned_trigger = trigger_model._base_manager.create(
            org=org,
            path="binned",
            provider_type="direct",
            active=False,
            soft_deleted_at=binned_at,
        )
        direct_config_model._base_manager.create(
            trigger=binned_trigger, active=False, soft_deleted_at=binned_at
        )
        auth_model._base_manager.create(
            trigger=binned_trigger,
            kind="webhook",
            secret=secret("BINNED_KEY"),
            active=False,
            soft_deleted_at=binned_at,
        )
        before = _trigger_state(old_apps)

        new_apps = _migrate(AFTER)

        assert _trigger_state(new_apps) == before
        assert set(before) == {"via-ngrok", "via-direct", "no-provider", "binned"}
        assert before["via-direct"][1] is False
        assert before["binned"][2] is False
        assert "provider_type" not in _columns("tables_webhooktrigger")
        assert not {"tables_ngrokwebhookconfig", "tables_directwebhookconfig"} & set(
            connection.introspection.table_names()
        )
        # The ngrok token is the user's secret, not the tunnel's: it stays.
        assert new_apps.get_model("tables", "Secret")._base_manager.filter(
            pk=ngrok_token.pk
        ).exists()

        reverted_apps = _migrate(BEFORE)

        assert _trigger_state(reverted_apps) == before
        reverted_trigger_model = reverted_apps.get_model("tables", "WebhookTrigger")
        assert set(reverted_trigger_model._base_manager.values_list("provider_type", flat=True)) == {
            None
        }
        assert not reverted_apps.get_model("tables", "NgrokWebhookConfig")._base_manager.exists()
        assert not reverted_apps.get_model("tables", "DirectWebhookConfig")._base_manager.exists()
    finally:
        _migrate_to_leaves()
