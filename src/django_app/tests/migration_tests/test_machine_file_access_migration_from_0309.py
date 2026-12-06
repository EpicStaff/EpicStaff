"""tables 0310 runs the conversion when the database migrates from 0309.

Its own module: a transactional test, whose flush needs the latest tables, cannot share a
module that keeps the tables at 0310.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader

from tests.migration_tests.test_machine_file_access_migration import BEFORE, MIGRATION, World, allow


@pytest.fixture
def restore_latest_schema():
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_migrating_from_0309_converts_the_flags(restore_latest_schema):
    MigrationExecutor(connection).migrate([BEFORE])
    world = World(MigrationLoader(None, ignore_no_migrations=True).project_state(BEFORE).apps)
    node = world.node("PythonNode", world.flow("reports/"), storage_grant_write=True)

    MigrationExecutor(connection).migrate([MIGRATION])

    assert world.list_rows(node) == {"reports/": allow("can_edit")}
