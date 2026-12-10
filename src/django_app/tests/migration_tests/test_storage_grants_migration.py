"""tables 0287 and storage_credentials 0002 add storage grants.

Invariant: a node that existed before the columns gets every box ticked, so its runs keep
today's access. New nodes starting unticked, which nodes have grants, and several accounts
per session are pinned by tests/model_tests/test_storage_grant_models.py.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

TABLES_BEFORE = ("tables", "0286_rename_filter_preset_org_indexes")
TABLES_AFTER = ("tables", "0287_storage_grants")
ACCOUNTS_BEFORE = ("storage_credentials", "0001_initial")
ACCOUNTS_AFTER = ("storage_credentials", "0002_session_accounts")

CODE_NODE_FLAGS = ("storage_grant_read", "storage_grant_write", "storage_grant_delete")
CDT_FLAGS = tuple(f"{slot}_{flag}" for slot in ("pre", "post") for flag in CODE_NODE_FLAGS)

MODEL_OF_NODE = {
    "python": "PythonNode",
    "webhook": "WebhookTriggerNode",
    "cdt": "ClassificationDecisionTableNode",
}


def _migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))
    return MigrationExecutor(connection).loader.project_state(list(targets)).apps


@pytest.fixture
def restore_latest_schema():
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_existing_grant_nodes_get_every_box(restore_latest_schema):
    old_apps = _migrate(TABLES_BEFORE, ACCOUNTS_BEFORE)
    organization = old_apps.get_model("rbac", "Organization").objects.create(
        name="grants-migration"
    )
    graph = old_apps.get_model("tables", "Graph").objects.create(name="g", org=organization)
    code = old_apps.get_model("tables", "PythonCode").objects.create(code="x", entrypoint="main")
    extra = {
        "python": {"python_code": code},
        "webhook": {"python_code": code, "node_name": f"hook-{code.pk}"},
    }
    node_pks = {
        name: old_apps.get_model("tables", model_name)
        .objects.create(graph_id=graph.pk, **extra.get(name, {}))
        .pk
        for name, model_name in MODEL_OF_NODE.items()
    }

    new_apps = _migrate(TABLES_AFTER, ACCOUNTS_AFTER)

    def stored(name):
        return new_apps.get_model("tables", MODEL_OF_NODE[name]).objects.get(pk=node_pks[name])

    for name in ("python", "webhook"):
        assert [getattr(stored(name), flag) for flag in CODE_NODE_FLAGS] == [True, True, True]
    assert [getattr(stored("cdt"), flag) for flag in CDT_FLAGS] == [True] * 6
