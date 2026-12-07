"""The documents django_app and a plugin node exchange about upgrades, backups and restores."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from src.shared.models.plugin_nodes import (
    MAX_APPLIED_MIGRATIONS,
    MAX_BACKUPS_PER_PLACEMENT,
    BackupFileReport,
    DatabaseReport,
    DesiredPlacement,
    DesiredState,
    PlacementReport,
    UpgradeAdvance,
    backup_file_name,
    database_names_for,
    is_reportable_ledger_entry,
)

INSTALLATION_ID = "0f8c2d4e6a1b3c5d7e9f0a2b4c6d8e0f"
DIGEST = "d" * 64
BACKUP_NAME = "20261021T101500Z-u7-pre_upgrade.dump"


def _package(version="0.6.0", package_id=1):
    return {
        "package_id": package_id,
        "version": version,
        "sha256": "a" * 64,
        "size": 1024,
        "trust": "trusted",
        "signer_public_key": "RWQ" + "x" * 53,
    }


def _runtime(**changes):
    return {
        "python": "3.12",
        "entrypoint": "plugin.app:app",
        "port": 20001,
        "unix_uid": 20000,
        "memory_mb": 256,
        "cpu_priority": "normal",
        **changes,
    }


def _upgrade(stage="preparing", **changes):
    return {
        "upgrade_id": 7,
        "stage": stage,
        "from_version": "0.6.0",
        "target": _package("0.7.0", package_id=2),
        "target_runtime": _runtime(memory_mb=512),
        "backup": "required",
        "backup_bytes_needed": 4096,
        **changes,
    }


def _database():
    names = database_names_for("weather")
    return {
        "server": {"name": "plugins_db", "host": "plugins_db", "port": 5432},
        "installation_id": INSTALLATION_ID,
        "database_name": names.database,
        "owner_role": names.owner_role,
        "app_role": names.app_role,
        "job_role": names.job_role,
        "connection_limit": 3,
        "statement_timeout_seconds": 10,
    }


def _placement(upgrade=None, **changes):
    stopped_for_upgrade = upgrade is not None and upgrade["stage"] != "preparing"
    placement = {
        "placement_id": 1,
        "plugin_identifier": "weather",
        "desired_state": "running",
        "restart_generation": 0,
        "package": upgrade["target"] if stopped_for_upgrade else _package(),
        "runtime": upgrade["target_runtime"] if stopped_for_upgrade else _runtime(),
        "credentials_revision": "b" * 64,
        "settings_revision": 0,
        "database": _database(),
        **changes,
    }
    if upgrade is not None:
        placement["upgrade"] = upgrade
    return placement


def _restore(**changes):
    return {
        "restore_id": 3,
        "upgrade_id": 7,
        "backup_file": BACKUP_NAME,
        "backup_sha256": DIGEST,
        **changes,
    }


def _backup(**changes):
    return {
        "file_name": BACKUP_NAME,
        "installation_id": INSTALLATION_ID,
        "upgrade_id": 7,
        "reason": "pre_upgrade",
        "version": "0.6.0",
        "size_bytes": 4096,
        "sha256": DIGEST,
        "created_at": "2026-10-21T10:15:00.250Z",
        **changes,
    }


def _placement_report(**changes):
    return {
        "placement_id": 1,
        "observed_state": "stopped",
        "health": "unknown",
        "restarts": 0,
        **changes,
    }


def _database_report(**changes):
    return {
        "installation_id": INSTALLATION_ID,
        "state": "ready",
        "applied_migrations": ["001_weather.sql"],
        **changes,
    }


# ---- backup files ----


@pytest.mark.parametrize(
    "name",
    [
        "20261021T101500-u7-pre_upgrade.dump",
        "20261021T101500Z-u0-pre_upgrade.dump",
        "20261021T101500Z-u7-before_upgrade.dump",
        "20261021T101500Z-u7-pre_upgrade.dump.json",
        "20261021T101500Z-u7-pre_upgrade.dump\n",
        "../20261021T101500Z-u7-pre_upgrade.dump",
        "weather/20261021T101500Z-u7-pre_upgrade.dump",
    ],
)
def test_anything_else_is_not_a_backup_file_name(name):
    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(_placement(backups_to_delete=[name]))


def test_a_backup_file_name_is_built_in_utc_to_the_second_and_a_report_accepts_it():
    taken = datetime(2026, 10, 21, 13, 15, 0, 750_000, tzinfo=timezone(timedelta(hours=3)))

    name = backup_file_name(taken, 7, "pre_upgrade")

    assert name == BACKUP_NAME
    assert BackupFileReport.model_validate(_backup(file_name=name)).file_name == BACKUP_NAME


@pytest.mark.parametrize(
    ("created_at", "upgrade_id", "reason"),
    [
        (datetime(2026, 10, 21, 10, 15), 7, "pre_upgrade"),
        (datetime(2026, 10, 21, 10, 15, tzinfo=UTC), 0, "pre_upgrade"),
        (datetime(2026, 10, 21, 10, 15, tzinfo=UTC), 10**19, "pre_upgrade"),
        (datetime(2026, 10, 21, 10, 15, tzinfo=UTC), 7, "nightly"),
    ],
)
def test_a_backup_file_name_is_not_built_from_values_the_pattern_refuses(created_at, upgrade_id, reason):
    with pytest.raises(ValueError):
        backup_file_name(created_at, upgrade_id, reason)


@pytest.mark.parametrize("changes", [{"upgrade_id": 8}, {"reason": "pre_restore"}])
def test_a_backup_whose_name_names_another_upgrade_or_reason_is_refused(changes):
    with pytest.raises(ValidationError):
        BackupFileReport.model_validate(_backup(**changes))


def test_a_placement_asks_to_delete_at_most_the_backups_a_node_reports():
    names = [f"20261021T1015{second:02d}Z-u7-pre_restore.dump" for second in range(MAX_BACKUPS_PER_PLACEMENT)]

    assert len(DesiredPlacement.model_validate(_placement(backups_to_delete=names)).backups_to_delete) == (
        MAX_BACKUPS_PER_PLACEMENT
    )
    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(_placement(backups_to_delete=[*names, "20261021T101600Z-u7-pre_restore.dump"]))


def test_a_report_lists_at_most_the_backups_a_placement_may_hold():
    backups = [_backup() for _ in range(MAX_BACKUPS_PER_PLACEMENT + 1)]

    with pytest.raises(ValidationError):
        PlacementReport.model_validate(_placement_report(backups=backups))


# ---- the migration ledger ----


@pytest.mark.parametrize(
    ("name", "sha256", "reportable"),
    [
        ("001_weather.sql", DIGEST, True),
        ("001_weather.sql", "D" * 64, False),
        ("001_weather.sql", "d" * 63, False),
        ("001_weather.sql", b"d" * 64, False),
        ("001_weather.sql", None, False),
        ("1_weather.sql", DIGEST, False),
        (1, DIGEST, False),
        ("001_" + "a" * 248 + ".sql", DIGEST, False),
    ],
)
def test_only_a_package_migration_name_with_a_hex_digest_is_a_reportable_ledger_entry(name, sha256, reportable):
    assert is_reportable_ledger_entry(name, sha256) is reportable


@pytest.mark.parametrize(
    "entry",
    [
        {"name": "001_weather.sql", "sha256": "D" * 64},
        {"name": "001_Weather.sql", "sha256": DIGEST},
        {"name": "001_weather.sql"},
    ],
)
def test_a_report_refuses_a_ledger_entry_that_is_not_reportable(entry):
    with pytest.raises(ValidationError):
        DatabaseReport.model_validate(_database_report(ledger=[entry]))


def test_a_ledger_holds_at_most_as_many_entries_as_a_package_has_migration_numbers():
    entries = [{"name": f"{number:03d}_m.sql", "sha256": DIGEST} for number in range(1000)]

    assert len(DatabaseReport.model_validate(_database_report(ledger=entries)).ledger) == MAX_APPLIED_MIGRATIONS
    with pytest.raises(ValidationError):
        DatabaseReport.model_validate(_database_report(ledger=[*entries, entries[0]]))


# ---- the upgrade's stages ----


def test_while_preparing_the_placement_runs_the_current_version_next_to_the_target():
    placement = DesiredPlacement.model_validate(
        _placement(
            upgrade=_upgrade(),
            hook_jobs=[{"job_id": 4, "kind": "upgrade", "organization_id": 9}],
        )
    )

    assert (placement.package.version, placement.upgrade.target.version) == ("0.6.0", "0.7.0")
    assert placement.hook_jobs[0].kind == "upgrade"


def test_while_preparing_the_target_is_never_the_placement_s_package():
    upgrade = _upgrade()

    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(_placement(upgrade=upgrade, package=upgrade["target"]))


@pytest.mark.parametrize("stage", ["maintenance", "migrating"])
def test_from_maintenance_on_the_placement_runs_the_target(stage):
    placement = DesiredPlacement.model_validate(_placement(upgrade=_upgrade(stage)))

    assert placement.package == placement.upgrade.target
    assert placement.runtime == placement.upgrade.target_runtime


@pytest.mark.parametrize("changes", [{"package": _package()}, {"runtime": _runtime()}])
def test_from_maintenance_on_a_package_or_runtime_other_than_the_target_s_is_refused(changes):
    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(_placement(upgrade=_upgrade("maintenance"), **changes))


@pytest.mark.parametrize("stage", ["maintenance", "migrating"])
def test_no_hook_job_is_listed_while_the_plugin_is_stopped_for_an_upgrade(stage):
    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(
            _placement(
                upgrade=_upgrade(stage),
                hook_jobs=[{"job_id": 4, "kind": "install", "organization_id": 9}],
            )
        )


@pytest.mark.parametrize("stage", ["preparing", "maintenance"])
@pytest.mark.parametrize("field", ["port", "unix_uid"])
def test_an_upgrade_never_moves_the_placement_to_another_port_or_user(stage, field):
    upgrade = _upgrade(stage, target_runtime=_runtime(**{field: 20999}))

    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(_placement(upgrade=upgrade, runtime=_runtime()))


def test_the_upgrade_rules_still_apply_when_the_desired_state_is_read_leniently():
    upgrade = _upgrade()
    state = {
        "format": 1,
        "node": {"name": "node-1"},
        "revision": "c" * 64,
        "generated_at": "2026-10-21T10:00:00Z",
        "placements": [_placement(upgrade=upgrade, package=upgrade["target"])],
    }

    with pytest.raises(ValidationError):
        DesiredState.model_validate(state, extra="ignore")


def test_a_backup_never_comes_with_the_request_for_maintenance():
    with pytest.raises(ValidationError):
        UpgradeAdvance.model_validate({"to": "maintenance", "backup": _backup()})
    assert UpgradeAdvance.model_validate({"to": "migrations", "backup": _backup()}).backup.file_name == BACKUP_NAME


# ---- restores ----


@pytest.mark.parametrize("failed", [False, True], ids=["migrating", "failed"])
def test_a_restore_of_the_open_upgrade_s_backup_is_asked_for_while_migrating(failed):
    placement = DesiredPlacement.model_validate(
        _placement(upgrade=_upgrade("migrating", backup="taken", failed=failed), restore=_restore())
    )

    assert placement.restore.backup_file == BACKUP_NAME


@pytest.mark.parametrize(
    ("upgrade", "restore"),
    [
        (None, _restore()),
        (_upgrade("maintenance"), _restore()),
        (_upgrade("migrating"), _restore(upgrade_id=8)),
    ],
)
def test_a_restore_outside_the_open_upgrade_s_migrating_stage_is_refused(upgrade, restore):
    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(_placement(upgrade=upgrade, restore=restore))


def test_a_restore_needs_the_placement_s_database():
    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(_placement(upgrade=_upgrade("migrating"), restore=_restore(), database=None))


def test_the_backup_being_restored_is_never_also_deleted():
    with pytest.raises(ValidationError):
        DesiredPlacement.model_validate(
            _placement(
                upgrade=_upgrade("migrating"),
                restore=_restore(),
                backups_to_delete=[BACKUP_NAME],
            )
        )
