"""A node's backup inventory in its reports: a backup naming another plugin's upgrade, and a
restore's way back linked once a report lists it."""

from datetime import timedelta

import pytest
from plugins.models import PluginDatabaseBackup, PluginDatabaseRestore, PluginUpgrade

from tests.plugins_tests.upgrade_fixtures import (  # noqa: F401 (fixtures)
    TAKEN_AT,
    advance_url,
    backup_body,
    database_report,
    newer,
    send_report,
    upgrade_of,
    weather,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]


@pytest.fixture
def failed_migration(weather, newer, upgrade_of, node_client, django_capture_on_commit_callbacks):
    upgrade = upgrade_of(newer())
    with django_capture_on_commit_callbacks(execute=True):
        node_client.post(advance_url(upgrade.pk), {"to": "maintenance"}, format="json")
    node_client.post(advance_url(upgrade.pk), {"to": "migrations", "backup": backup_body(upgrade)}, format="json")
    PluginUpgrade.objects.filter(pk=upgrade.pk).update(failed_at=upgrade.started_at, step="migrate", last_error="boom")
    upgrade.refresh_from_db()
    return upgrade


def _pre_restore(upgrade, minutes: int) -> dict:
    return backup_body(upgrade, reason="pre_restore", taken_at=TAKEN_AT + timedelta(minutes=minutes))


def test_a_backup_naming_another_plugin_s_upgrade_is_recorded_without_one(
    failed_migration, weather, node_client, database_plugin
):
    other = database_plugin(id="tides")
    foreign = PluginUpgrade.objects.create(plugin=other, from_version="0.1.0", to_version="0.2.0", stage="done")
    body = backup_body(failed_migration, reason="pre_restore", upgrade_id=foreign.pk)

    send_report(node_client, weather, database=database_report(weather), backups=[body])

    assert PluginDatabaseBackup.objects.get(file_name=body["file_name"]).upgrade_id is None


def _restore_reported(superadmin_client, node_client, weather, failed_migration, *, state, step, pre_restore, backups=None):
    response = superadmin_client.post(
        f"/api/admin/plugins/weather/backups/{failed_migration.backup_id}/restore/",
        {"verification_phrase": "restore-weather"},
        format="json",
    )
    assert response.status_code == 202, response.content
    restore = PluginDatabaseRestore.objects.order_by("-pk").first()
    send_report(
        node_client,
        weather,
        observed_state="stopped",
        health="unknown",
        **({} if backups is None else {"backups": backups}),
        restore={"restore_id": restore.pk, "state": state, "step": step, "pre_restore_backup": pre_restore},
    )
    restore.refresh_from_db()
    return restore


@pytest.mark.parametrize(("state", "step"), [("succeeded", "assert"), ("failed", "recreate")])
def test_a_pre_restore_backup_listed_only_after_the_restore_ended_is_linked_then(
    failed_migration, weather, superadmin_client, node_client, state, step
):
    pre_restore = _pre_restore(failed_migration, 5)
    restore = _restore_reported(
        superadmin_client, node_client, weather, failed_migration, state=state, step=step, pre_restore=pre_restore["file_name"]
    )
    assert (restore.state, restore.pre_restore_backup_id) == (state, None)

    send_report(node_client, weather, database=database_report(weather), backups=[backup_body(failed_migration), pre_restore])

    restore.refresh_from_db()
    assert restore.pre_restore_backup.file_name == pre_restore["file_name"]


def test_a_pre_restore_backup_listed_in_the_same_report_is_linked_at_once(
    failed_migration, weather, superadmin_client, node_client
):
    pre_restore = _pre_restore(failed_migration, 5)

    restore = _restore_reported(
        superadmin_client,
        node_client,
        weather,
        failed_migration,
        state="succeeded",
        step="assert",
        pre_restore=pre_restore["file_name"],
        backups=[backup_body(failed_migration), pre_restore],
    )

    assert restore.pre_restore_backup.file_name == pre_restore["file_name"]
