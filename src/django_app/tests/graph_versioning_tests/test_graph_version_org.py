"""Every flow version records its flow's organization.

Saving a version stamps the flow's org, and the migration that adds the column fills it
in from the flow for versions saved before it existed, binned ones included; it reverses.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph, GraphVersion
from tests.rbac_cross_org_fixtures import beta  # noqa: F401

BEFORE = [("tables", "0313_session_trigger_dispatch_root_session")]
AFTER = [("tables", "0314_graphversion_org")]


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


def _binned() -> dict:
    return {"active": False, "soft_deleted_at": timezone.now()}


@pytest.mark.django_db
def test_save_version_records_the_flow_org(beta):
    beta_flow = Graph.objects.create(name="beta-flow", org=beta)

    version = GraphVersioningService().save_version(beta_flow, name="v1")

    assert GraphVersion.objects.get(pk=version.pk).org_id == beta.id


@pytest.mark.django_db(transaction=True)
def test_migration_fills_every_version_org_from_its_flow_and_reverses():
    try:
        old_apps = _migrate(BEFORE)
        organization_model = old_apps.get_model("rbac", "Organization")
        graph_model = old_apps.get_model("tables", "Graph")
        version_model = old_apps.get_model("tables", "GraphVersion")
        acme_org = organization_model._base_manager.create(name="version-org-acme")
        beta_org = organization_model._base_manager.create(name="version-org-beta")
        acme_flow = graph_model._base_manager.create(name="acme-flow", org=acme_org)
        beta_flow = graph_model._base_manager.create(name="beta-flow", org=beta_org)
        binned_flow = graph_model._base_manager.create(
            name="binned-flow", org=beta_org, **_binned()
        )
        version_model._base_manager.create(graph=acme_flow, name="acme-live", snapshot={})
        version_model._base_manager.create(
            graph=acme_flow, name="acme-binned", snapshot={}, **_binned()
        )
        version_model._base_manager.create(graph=beta_flow, name="beta-live", snapshot={})
        version_model._base_manager.create(
            graph=binned_flow, name="of-binned-flow", snapshot={}, **_binned()
        )

        new_apps = _migrate(AFTER)

        new_version_model = new_apps.get_model("tables", "GraphVersion")
        assert dict(new_version_model._base_manager.values_list("name", "org_id")) == {
            "acme-live": acme_org.id,
            "acme-binned": acme_org.id,
            "beta-live": beta_org.id,
            "of-binned-flow": beta_org.id,
        }

        _migrate(BEFORE)

        assert "org_id" not in _columns("tables_graphversion")
    finally:
        _migrate_to_leaves()
