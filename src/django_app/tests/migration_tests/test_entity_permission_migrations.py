"""rbac 0017 applies the strict View rule to stored roles and seeds the computed mask.

Invariants: a role that holds an action of a resource type without View gains View and
loses nothing; every other row keeps its actions; afterwards `allowed_permissions` holds
every action of `permissions` and has lost none of its own; each role that gained View is
named in a logged warning.

The migration changes no schema, so its function is called with the app registry as of
0017 inside the test's own transaction: the database never leaves the latest state. One
test goes through `migrate` instead, to pin that the migration runs that function.
"""

from importlib import import_module

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.db.models import F
from loguru import logger

from rbac.models.enums import Permission

BEFORE = ("rbac", "0016_entity_permissions")
MIGRATION = ("rbac", "0017_entity_permission_defaults")
migration = import_module(f"rbac.migrations.{MIGRATION[1]}")

VIEW = int(Permission.READ)
EDIT = int(Permission.UPDATE)
USE = int(Permission.USE)
LIST = int(Permission.LIST)

ORGANIZATION_NAME = "Strict View Organization"

pytestmark = pytest.mark.django_db


class Migrator:
    """Stores roles as they were before 0017, runs it, and reads the rows it left."""

    def __init__(self, migration_apps):
        self._apps = migration_apps
        self._organization_id = (
            migration_apps.get_model("rbac", "Organization")
            .objects.create(name=ORGANIZATION_NAME)
            .pk
        )

    def create_roles(self, names, masks, **row_fields):
        """Give each named custom role one row per `{resource_type: mask}` entry.

        Unless given in `row_fields`, `allowed_permissions` stays 0, the value every row
        has when 0017 starts at the upgrade.
        """
        role_model = self._apps.get_model("rbac", "Role")
        role_permission_model = self._apps.get_model("rbac", "RolePermission")
        roles = role_model.objects.bulk_create(
            role_model(name=name, org_id=self._organization_id) for name in names
        )
        role_permission_model.objects.bulk_create(
            role_permission_model(
                role=role, resource_type=resource_type, permissions=mask, **row_fields
            )
            for role in roles
            for resource_type, mask in masks.items()
        )

    def migrate(self):
        """Run the function of 0017 and return the organization's rows."""
        migration.apply_entity_permission_defaults(self._apps, None)
        return self.rows()

    def rows(self):
        """Return the organization's rows as `{(role name, resource type): row}`."""
        rows = (
            self._apps.get_model("rbac", "RolePermission")
            .objects.filter(role__org_id=self._organization_id)
            .select_related("role")
        )
        return {(row.role.name, row.resource_type): row for row in rows}


def _masks(rows):
    return {key: (row.permissions, row.allowed_permissions) for key, row in rows.items()}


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


@pytest.fixture
def logged_warnings():
    """WARNING messages logged through loguru during the test (caplog does not see loguru)."""
    messages = []
    sink_id = logger.add(
        lambda message: messages.append(message.record["message"]), level="WARNING"
    )
    yield messages
    logger.remove(sink_id)


def test_role_with_edit_without_view_gets_view(migrator):
    migrator.create_roles(["Flow editor"], {"flows": EDIT})

    rows = migrator.migrate()

    assert _masks(rows) == {("Flow editor", "flows"): (VIEW | EDIT, VIEW | EDIT)}


def test_role_that_was_valid_is_unchanged(migrator, logged_warnings):
    migrator.create_roles(["Flow maintainer"], {"flows": VIEW | EDIT, "agents": VIEW})

    rows = migrator.migrate()

    assert _masks(rows) == {
        ("Flow maintainer", "flows"): (VIEW | EDIT, VIEW | EDIT),
        ("Flow maintainer", "agents"): (VIEW, VIEW),
    }
    assert not [message for message in logged_warnings if "Flow maintainer" in message]


def test_action_only_resource_without_read_is_left_alone(migrator, monkeypatch):
    # Every resource type of the catalog offers View today, so the migration's own table
    # is given one that offers Edit only.
    monkeypatch.setitem(migration._ACTIONS_BY_RESOURCE_TYPE, "report_exports", EDIT)
    migrator.create_roles(["Report exporter"], {"report_exports": EDIT})

    rows = migrator.migrate()

    assert _masks(rows) == {("Report exporter", "report_exports"): (EDIT, EDIT)}


def test_unknown_resource_type_is_left_alone(migrator):
    migrator.create_roles(["Report exporter"], {"report_exports": EDIT})

    rows = migrator.migrate()

    assert _masks(rows) == {("Report exporter", "report_exports"): (EDIT, EDIT)}


def test_row_holding_no_action_of_its_resource_type_is_left_alone(migrator):
    # `list` is an action of no resource type and `use` is none of agents: these rows
    # grant nothing, so there is nothing View would be needed for.
    migrator.create_roles(["Leftover bits"], {"flows": LIST, "agents": USE, "tools": 0})

    rows = migrator.migrate()

    assert _masks(rows) == {
        ("Leftover bits", "flows"): (LIST, LIST),
        ("Leftover bits", "agents"): (USE, USE),
        ("Leftover bits", "tools"): (0, 0),
    }


def test_view_is_added_next_to_bits_that_are_no_action_and_they_are_kept(migrator):
    migrator.create_roles(["Flow editor with leftovers"], {"flows": EDIT | LIST})

    rows = migrator.migrate()

    assert _masks(rows) == {
        ("Flow editor with leftovers", "flows"): (VIEW | EDIT | LIST, VIEW | EDIT | LIST)
    }


def test_applying_again_keeps_actions_of_own_rules_and_the_new_entities_choice(migrator):
    # The state a role can reach after the upgrade: Edit comes from a rule on one flow,
    # and an administrator switched off default actions for new flows.
    migrator.create_roles(
        ["Reader with a rule"],
        {"flows": VIEW},
        allowed_permissions=VIEW | EDIT,
        auto_grant_new_entities=False,
    )

    rows = migrator.migrate()

    assert _masks(rows) == {("Reader with a rule", "flows"): (VIEW, VIEW | EDIT)}
    assert rows[("Reader with a rule", "flows")].auto_grant_new_entities is False


def test_built_in_roles_get_the_computed_mask_too(migrator, migration_apps):
    built_in_rows = migration_apps.get_model("rbac", "RolePermission").objects.filter(
        role__is_built_in=True
    )
    built_in_rows.update(allowed_permissions=0)

    migrator.migrate()

    assert built_in_rows.exists()
    assert not built_in_rows.exclude(allowed_permissions=F("permissions")).exists()


def test_roles_that_gained_view_are_named_in_a_logged_warning(migrator, logged_warnings):
    migrator.create_roles(["Flow editor"], {"flows": EDIT, "agents": VIEW})
    migrator.create_roles(["Reader"], {"flows": VIEW})

    migrator.migrate()

    about_view = [message for message in logged_warnings if "View added" in message]
    assert len(about_view) == 1
    assert "'Flow editor'" in about_view[0]
    assert "resource_type=flows" in about_view[0]
    assert f"'{ORGANIZATION_NAME}'" in about_view[0]


def test_migration_runs_twice_without_changes(migrator, logged_warnings):
    migrator.create_roles(["Flow editor"], {"flows": EDIT, "agents": VIEW})
    expected = {
        ("Flow editor", "flows"): (VIEW | EDIT, VIEW | EDIT),
        ("Flow editor", "agents"): (VIEW, VIEW),
    }
    assert _masks(migrator.migrate()) == expected
    logged_warnings.clear()

    rows = migrator.migrate()

    assert _masks(rows) == expected
    assert not [message for message in logged_warnings if "View added" in message]


def test_view_is_added_in_every_batch(migrator):
    # One role more than two full batches of 1000.
    names = [f"Flow editor {number}" for number in range(2001)]
    migrator.create_roles(names, {"flows": EDIT})

    rows = migrator.migrate()

    assert len(rows) == 2001
    assert {row.permissions for row in rows.values()} == {VIEW | EDIT}


@pytest.mark.django_db(transaction=True)
def test_migrating_from_0016_applies_the_rule(migration_apps, restore_latest_schema):
    MigrationExecutor(connection).migrate([BEFORE])
    migrator = Migrator(migration_apps)
    migrator.create_roles(["Flow editor"], {"flows": EDIT})

    MigrationExecutor(connection).migrate([MIGRATION])

    assert _masks(migrator.rows()) == {("Flow editor", "flows"): (VIEW | EDIT, VIEW | EDIT)}
