"""tables 0303 turns the localhost webhook provider into the direct provider, and back."""

import uuid

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [("tables", "0302_classificationdecisiontablenode_fallback_llm_config")]
AFTER = [("tables", "0303_direct_webhook_config")]


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _provider_by_path(apps) -> dict[str, str | None]:
    trigger_model = apps.get_model("tables", "WebhookTrigger")
    return dict(trigger_model._base_manager.values_list("path", "provider_type"))


@pytest.mark.django_db(transaction=True)
def test_localhost_triggers_become_direct_with_their_config_row_and_come_back():
    """A trigger in the recycle bin is renamed too: restoring it must not bring back a
    provider the code no longer knows. A trigger that had no config row (one created by an
    import) gets one, or it would be direct and unreachable."""
    try:
        old_apps = _migrate(BEFORE)
        organization = old_apps.get_model("rbac", "Organization").objects.create(
            name="direct-migration-org"
        )
        trigger_model = old_apps.get_model("tables", "WebhookTrigger")
        localhost_config_model = old_apps.get_model("tables", "LocalhostWebhookConfig")
        live = trigger_model._base_manager.create(
            org=organization, path="live-local", provider_type="localhost"
        )
        binned = trigger_model._base_manager.create(
            org=organization,
            path="binned-local",
            provider_type="localhost",
            active=False,
            soft_deleted_at=timezone.now(),
        )
        trigger_model._base_manager.create(
            org=organization, path="tunnelled", provider_type="ngrok"
        )
        trigger_model._base_manager.create(org=organization, path="unconfigured")
        imported = trigger_model._base_manager.create(
            org=organization, path="imported-local", provider_type="localhost"
        )
        imported_binned_batch = uuid.uuid4()
        imported_binned = trigger_model._base_manager.create(
            org=organization,
            path="imported-binned-local",
            provider_type="localhost",
            active=False,
            soft_deleted_at=timezone.now(),
            soft_delete_batch=imported_binned_batch,
        )
        localhost_config_model._base_manager.create(
            trigger=live, name="local", domain="localhost:8009"
        )
        localhost_config_model._base_manager.create(
            trigger=binned, name="local", active=False, soft_deleted_at=timezone.now()
        )

        new_apps = _migrate(AFTER)

        assert _provider_by_path(new_apps) == {
            "live-local": "direct",
            "binned-local": "direct",
            "tunnelled": "ngrok",
            "unconfigured": None,
            "imported-local": "direct",
            "imported-binned-local": "direct",
        }
        direct_config_model = new_apps.get_model("tables", "DirectWebhookConfig")
        assert set(direct_config_model._base_manager.values_list("trigger_id", "active")) == {
            (live.pk, True),
            (binned.pk, False),
            (imported.pk, True),
            (imported_binned.pk, False),
        }
        # Restoring the trigger restores what shares its batch, so the new row must share it.
        assert (
            direct_config_model._base_manager.get(trigger_id=imported_binned.pk).soft_delete_batch
            == imported_binned_batch
        )

        reverted_apps = _migrate(BEFORE)

        assert _provider_by_path(reverted_apps) == {
            "live-local": "localhost",
            "binned-local": "localhost",
            "tunnelled": "ngrok",
            "unconfigured": None,
            "imported-local": "localhost",
            "imported-binned-local": "localhost",
        }
        reverted_config_model = reverted_apps.get_model("tables", "LocalhostWebhookConfig")
        assert set(reverted_config_model._base_manager.values_list("trigger_id", "name")) == {
            (live.pk, ""),
            (binned.pk, ""),
            (imported.pk, ""),
            (imported_binned.pk, ""),
        }
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
