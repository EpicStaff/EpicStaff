"""rbac 0023 keeps what stored custom roles could do after writes became checked per item.

Invariants: a custom role that holds what a write needed before gains what it needs now,
in both `permissions` and `allowed_permissions`, with View next to every added action and
a new row for a resource type it had none of; every rule is decided on the actions held
before the upgrade, so an added bit triggers no further rule; no bit is ever removed, a
second run included; built-in roles are not touched.

The migration changes no schema, so its function is called with the app registry as of
0023 inside the test's own transaction. One test goes through `migrate` instead, to pin
that the migration runs that function.
"""

from importlib import import_module

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader

from rbac.models.enums import Permission

BEFORE = ("rbac", "0022_entity_permission_defaults")
MIGRATION = ("rbac", "0023_role_access_compensation")
migration = import_module(f"rbac.migrations.{MIGRATION[1]}")

CREATE = int(Permission.CREATE)
VIEW = int(Permission.READ)
EDIT = int(Permission.UPDATE)
DELETE = int(Permission.DELETE)
EXPORT = int(Permission.EXPORT)
RUN = int(Permission.USE)

# What the references of a flow, and of a surface, need: View on each referenced type.
VIEW_REFERENCED_BY_SURFACES = {"tools": VIEW, "knowledge_sources": VIEW, "files": VIEW}
VIEW_REFERENCED_BY_FLOWS = {"agents": VIEW, **VIEW_REFERENCED_BY_SURFACES}

pytestmark = pytest.mark.django_db


class Migrator:
    """Stores roles as they are after 0022, runs 0023, and reads the rows it left."""

    def __init__(self, migration_apps):
        self._apps = migration_apps
        self._organization_id = (
            migration_apps.get_model("rbac", "Organization")
            .objects.create(name="Compensation Organization")
            .pk
        )

    def create_role(self, name, masks, *, is_built_in=False, own_rule_bits=0):
        """Give the role one row per `{resource_type: Default Actions}` entry.

        `allowed_permissions` is the Default Actions plus `own_rule_bits`, as 0022 leaves it.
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


def _both_columns(masks):
    return {resource_type: (mask, mask) for resource_type, mask in masks.items()}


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
    "held, expected",
    [
        # Saving a version needs Edit on the flow; copying it, what its references need.
        # A copy needs no Export.
        (
            {"flows": VIEW | CREATE},
            {"flows": VIEW | CREATE | EDIT | RUN, **VIEW_REFERENCED_BY_FLOWS},
        ),
        # Editing a flow references subflows (Run) and agents, tools, sources, files.
        ({"flows": VIEW | EDIT}, {"flows": VIEW | EDIT | RUN, **VIEW_REFERENCED_BY_FLOWS}),
        # A row the role already has is widened, never added a second time.
        (
            {"flows": VIEW | EDIT, "tools": CREATE},
            {"flows": VIEW | EDIT | RUN, **VIEW_REFERENCED_BY_FLOWS, "tools": VIEW | CREATE},
        ),
        # Realtime part (Edit), copy (the owned surfaces' references).
        (
            {"agents": VIEW | CREATE},
            {"agents": VIEW | CREATE | EDIT, **VIEW_REFERENCED_BY_SURFACES},
        ),
        ({"agents": VIEW | DELETE}, {"agents": VIEW | DELETE | EDIT}),
        # Documents, RAGs, configurations and document copy (Edit).
        (
            {"knowledge_sources": VIEW | CREATE},
            {"knowledge_sources": VIEW | CREATE | EDIT},
        ),
        ({"knowledge_sources": VIEW | DELETE}, {"knowledge_sources": VIEW | DELETE | EDIT}),
        # Copy / move / rename into a folder (Create there).
        ({"files": VIEW | EDIT}, {"files": VIEW | EDIT | CREATE}),
        # Import from storage needs Export on each file.
        (
            {"knowledge_sources": VIEW | EDIT, "files": VIEW},
            {"knowledge_sources": VIEW | EDIT, "files": VIEW | EXPORT},
        ),
        # Chats and recordings follow their agent: delete needs Edit on voice and agents.
        ({"voice": VIEW | DELETE}, {"voice": VIEW | DELETE | EDIT, "agents": VIEW | EDIT}),
        ({"voice": VIEW}, {"voice": VIEW, "agents": VIEW}),
        # Channels follow their agent: any write needs Edit on it.
        ({"voice": VIEW | CREATE}, {"voice": VIEW | CREATE, "agents": VIEW | EDIT}),
        # Surfaces follow their owner agent; writing one references its content.
        ({"surfaces": VIEW}, {"surfaces": VIEW, "agents": VIEW}),
        (
            {"surfaces": VIEW | CREATE},
            {"surfaces": VIEW | CREATE, "agents": VIEW | EDIT, **VIEW_REFERENCED_BY_SURFACES},
        ),
        ({"surfaces": VIEW | DELETE}, {"surfaces": VIEW | DELETE, "agents": VIEW | EDIT}),
        # Nothing moved for these.
        ({"tools": VIEW | CREATE | DELETE}, {"tools": VIEW | CREATE | DELETE}),
        ({"flows": VIEW | EXPORT}, {"flows": VIEW | EXPORT}),
        ({"knowledge_sources": VIEW, "files": VIEW}, {"knowledge_sources": VIEW, "files": VIEW}),
    ],
)
def test_old_action_gains_what_is_needed_now(migrator, held, expected):
    migrator.create_role("Custom", held)

    assert migrator.migrate() == _both_columns(expected)


def test_bits_only_own_rules_give_are_kept(migrator):
    migrator.create_role("Custom", {"agents": VIEW | DELETE}, own_rule_bits=EXPORT)

    assert migrator.migrate() == {"agents": (VIEW | DELETE | EDIT, VIEW | DELETE | EDIT | EXPORT)}


def test_added_action_brings_view_when_it_is_missing(migrator):
    # Guards a database where View was removed by hand after 0022 applied the View rule.
    migrator.create_role("No view", {"agents": DELETE, "files": EDIT})

    assert migrator.migrate() == _both_columns(
        {"agents": DELETE | EDIT | VIEW, "files": EDIT | CREATE | VIEW}
    )


def test_built_in_role_is_not_touched(migrator):
    masks = {
        "flows": VIEW | DELETE,
        "voice": VIEW | DELETE,
        "files": VIEW | EDIT,
        "surfaces": VIEW | CREATE,
    }
    migrator.create_role("Built in", masks, is_built_in=True)

    assert migrator.migrate() == _both_columns(masks)


def test_rules_are_decided_on_the_actions_held_before_the_upgrade(migrator):
    # The Edit added for version deletes does not count as Edit held for the reference rule.
    migrator.create_role("Version deleter", {"flows": VIEW | DELETE})

    assert migrator.migrate() == _both_columns({"flows": VIEW | DELETE | EDIT})


def test_second_application_never_removes_a_bit(migrator):
    migrator.create_role(
        "Writer",
        {
            "flows": VIEW | DELETE,
            "knowledge_sources": VIEW | CREATE,
            "files": VIEW,
            "voice": VIEW | DELETE,
            "surfaces": VIEW | CREATE,
        },
    )
    first = migrator.migrate()

    second = migrator.migrate()

    assert first.keys() <= second.keys()
    for resource_type, (permissions, allowed_permissions) in first.items():
        assert second[resource_type][0] & permissions == permissions
        assert second[resource_type][1] & allowed_permissions == allowed_permissions


@pytest.mark.django_db(transaction=True)
def test_migrating_from_0022_applies_the_rules(migration_apps, restore_latest_schema):
    MigrationExecutor(connection).migrate([BEFORE])
    migrator = Migrator(migration_apps)
    migrator.create_role("Voice", {"voice": VIEW | DELETE})

    MigrationExecutor(connection).migrate([MIGRATION])

    assert migrator.masks() == _both_columns(
        {"voice": VIEW | DELETE | EDIT, "agents": VIEW | EDIT}
    )
