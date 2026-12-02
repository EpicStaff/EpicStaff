"""rbac 0018 keeps what stored custom roles could do after content writes moved to Edit / Export.

Invariants: a custom role that holds the action a content write needed before gains the
action it needs now, in both `permissions` and `allowed_permissions`, with View next to
it; no bit is ever removed; built-in roles are not touched; a second run adds nothing.

The migration changes no schema, so its function is called with the app registry as of
0018 inside the test's own transaction. One test goes through `migrate` instead, to pin
that the migration runs that function.
"""

from importlib import import_module

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader

from rbac.models.enums import Permission

BEFORE = ("rbac", "0017_entity_permission_defaults")
MIGRATION = ("rbac", "0018_role_access_compensation")
migration = import_module(f"rbac.migrations.{MIGRATION[1]}")

CREATE = int(Permission.CREATE)
VIEW = int(Permission.READ)
EDIT = int(Permission.UPDATE)
DELETE = int(Permission.DELETE)
EXPORT = int(Permission.EXPORT)

pytestmark = pytest.mark.django_db


class Migrator:
    """Stores roles as they are after 0017, runs 0018, and reads the rows it left."""

    def __init__(self, migration_apps):
        self._apps = migration_apps
        self._organization_id = (
            migration_apps.get_model("rbac", "Organization")
            .objects.create(name="Compensation Organization")
            .pk
        )

    def create_role(self, name, masks, *, is_built_in=False, own_rule_bits=0):
        """Give the role one row per `{resource_type: Default Actions}` entry.

        `allowed_permissions` is the Default Actions plus `own_rule_bits`, as 0017 leaves it.
        """
        role = self._apps.get_model("rbac", "Role").objects.create(
            name=name, org_id=self._organization_id, is_built_in=is_built_in
        )
        self._apps.get_model("rbac", "RolePermission").objects.bulk_create(
            self._apps.get_model("rbac", "RolePermission")(
                role=role,
                resource_type=resource_type,
                permissions=mask,
                allowed_permissions=mask | own_rule_bits,
            )
            for resource_type, mask in masks.items()
        )

    def migrate(self):
        migration.keep_custom_role_access(self._apps, None)
        return self.masks()

    def masks(self):
        """Return `{resource type: (permissions, allowed_permissions)}` of the organization."""
        rows = self._apps.get_model("rbac", "RolePermission").objects.filter(
            role__org_id=self._organization_id
        )
        return {row.resource_type: (row.permissions, row.allowed_permissions) for row in rows}


@pytest.fixture(scope="module")
def migration_apps():
    return MigrationLoader(None, ignore_no_migrations=True).project_state(MIGRATION).apps


@pytest.fixture
def migrator(migration_apps):
    return Migrator(migration_apps)


@pytest.fixture
def restore_latest_schema():
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.parametrize(
    "resource_type, held, expected",
    [
        ("flows", VIEW | CREATE, VIEW | CREATE | EDIT),
        ("flows", VIEW | DELETE, VIEW | DELETE | EDIT),
        ("agents", VIEW | CREATE, VIEW | CREATE | EDIT),
        ("agents", VIEW | DELETE, VIEW | DELETE | EDIT),
        ("tools", VIEW | CREATE, VIEW | CREATE | EDIT),
        ("tools", VIEW | DELETE, VIEW | DELETE | EDIT),
        ("knowledge_sources", VIEW | CREATE, VIEW | CREATE | EDIT),
        ("knowledge_sources", VIEW | DELETE, VIEW | DELETE | EDIT),
        ("flows", VIEW | EXPORT, VIEW | EXPORT),
    ],
)
def test_create_or_delete_on_content_owners_gains_edit(migrator, resource_type, held, expected):
    # A bit only an own rule gives stays in the computed mask.
    migrator.create_role("Owner", {resource_type: held}, own_rule_bits=EXPORT)

    masks = migrator.migrate()

    assert masks == {resource_type: (expected, expected | EXPORT)}


@pytest.mark.parametrize(
    "held, expected",
    [(VIEW | DELETE, VIEW | DELETE | EDIT), (VIEW | CREATE, VIEW | CREATE)],
)
def test_delete_on_voice_gains_edit(migrator, held, expected):
    migrator.create_role("Voice", {"voice": held})

    assert migrator.migrate() == {"voice": (expected, expected)}


@pytest.mark.parametrize(
    "masks, expected_files",
    [
        # Copy needed Edit on files, now Export.
        ({"files": VIEW | EDIT}, VIEW | EDIT | EXPORT),
        # Import from storage needed a knowledge write and View on files, now Export.
        ({"knowledge_sources": VIEW | EDIT, "files": VIEW}, VIEW | EXPORT),
        ({"knowledge_sources": VIEW | CREATE, "files": VIEW}, VIEW | EXPORT),
        ({"knowledge_sources": VIEW, "files": VIEW}, VIEW),
        ({"knowledge_sources": VIEW | EDIT, "files": 0}, 0),
    ],
)
def test_files_gain_export_for_copy_and_import_from_storage(migrator, masks, expected_files):
    migrator.create_role("Files", masks)

    assert migrator.migrate()["files"] == (expected_files, expected_files)


def test_added_action_brings_view_when_it_is_missing(migrator):
    migrator.create_role("No view", {"flows": DELETE, "files": EDIT})

    assert migrator.migrate() == {
        "flows": (DELETE | EDIT | VIEW, DELETE | EDIT | VIEW),
        "files": (EDIT | EXPORT | VIEW, EDIT | EXPORT | VIEW),
    }


def test_built_in_role_is_not_touched(migrator):
    masks = {"flows": VIEW | DELETE, "voice": VIEW | DELETE, "files": VIEW | EDIT}
    migrator.create_role("Built in", masks, is_built_in=True)

    assert migrator.migrate() == {
        resource_type: (mask, mask) for resource_type, mask in masks.items()
    }


def test_migration_runs_twice_without_changes(migrator):
    migrator.create_role(
        "Writer", {"flows": VIEW | DELETE, "knowledge_sources": VIEW | CREATE, "files": VIEW}
    )
    expected = {
        "flows": (VIEW | DELETE | EDIT, VIEW | DELETE | EDIT),
        "knowledge_sources": (VIEW | CREATE | EDIT, VIEW | CREATE | EDIT),
        "files": (VIEW | EXPORT, VIEW | EXPORT),
    }
    assert migrator.migrate() == expected

    assert migrator.migrate() == expected


@pytest.mark.django_db(transaction=True)
def test_migrating_from_0017_applies_the_rules(migration_apps, restore_latest_schema):
    MigrationExecutor(connection).migrate([BEFORE])
    migrator = Migrator(migration_apps)
    migrator.create_role("Voice", {"voice": VIEW | DELETE})

    MigrationExecutor(connection).migrate([MIGRATION])

    assert migrator.masks() == {"voice": (VIEW | DELETE | EDIT, VIEW | DELETE | EDIT)}
