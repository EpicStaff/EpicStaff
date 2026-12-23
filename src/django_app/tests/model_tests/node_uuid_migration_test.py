"""Migration 0262 on a database that already holds nodes: every row, soft-deleted ones
included, gets its own uuid, and no content hash changes."""

from importlib import import_module

import pytest
from django.apps import apps
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from tables.models import Graph
from tests.graph_node_builders import MULTIPLE_PER_GRAPH_NODE_MODELS, create_node

# The models frozen in the migration, not the current node registry: a node type added
# later has no table before the migration, so it cannot hold rows the migration gives a uuid.
NODE_MODELS = tuple(
    apps.get_model("tables", name)
    for name in import_module("tables.migrations.0262_node_uuid").NODE_MODEL_NAMES
)
MULTIPLE_PER_GRAPH_NODE_MODELS = tuple(
    model for model in MULTIPLE_PER_GRAPH_NODE_MODELS if model in NODE_MODELS
)

# The migrations run outside a test transaction: a later one adds an index concurrently,
# which Postgres refuses inside a transaction block.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("mock_telegram_service"),
]

MIGRATION_BEFORE_NODE_UUID = ("tables", "0261_merge_20261007_1300")


def _migrate(targets: list[tuple[str, str]]) -> None:
    MigrationExecutor(connection).migrate(targets)


def _migrate_to_leaves() -> None:
    _migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())


def _uuid_column(model):
    with connection.cursor() as cursor:
        description = connection.introspection.get_table_description(
            cursor, model._meta.db_table
        )
    return next((column for column in description if column.name == "uuid"), None)


@pytest.fixture
def existing_nodes(graph, default_org):
    """One active and one soft-deleted row of every node model, plus a second
    active row where the model allows several per graph."""
    soft_deleted_graph = Graph.objects.create(name="soft-deleted nodes", org=default_org)
    nodes = [create_node(model, graph) for model in NODE_MODELS]
    nodes += [create_node(model, graph) for model in MULTIPLE_PER_GRAPH_NODE_MODELS]
    for model in NODE_MODELS:
        soft_deleted = create_node(model, soft_deleted_graph)
        model._base_manager.filter(pk=soft_deleted.pk).update(
            active=False, soft_deleted_at=timezone.now()
        )
        nodes.append(soft_deleted)
    return nodes


@pytest.fixture
def latest_schema_afterwards(db):
    """Migrate back to the latest schema even when the test fails part-way: nothing rolls
    the schema back outside a test transaction, and later tests need it."""
    yield
    _migrate_to_leaves()


def test_migration_gives_existing_rows_distinct_uuids_and_keeps_content_hashes(
    latest_schema_afterwards, existing_nodes
):
    before = {
        (type(node), node.pk): (node.uuid, type(node)._base_manager.get(pk=node.pk).generate_hash())
        for node in existing_nodes
    }

    _migrate([MIGRATION_BEFORE_NODE_UUID])
    assert all(_uuid_column(model) is None for model in NODE_MODELS)
    _migrate_to_leaves()

    assert all(_uuid_column(model).null_ok is False for model in NODE_MODELS)
    after = {(model, pk): model._base_manager.get(pk=pk) for (model, pk) in before}
    migrated_uuids = [node.uuid for node in after.values()]
    assert all(migrated_uuids)
    assert len(set(migrated_uuids)) == len(existing_nodes)
    for key, node in after.items():
        uuid_before, hash_before = before[key]
        assert node.uuid != uuid_before
        assert node.generate_hash() == hash_before
    assert any(not node.active for node in after.values())
