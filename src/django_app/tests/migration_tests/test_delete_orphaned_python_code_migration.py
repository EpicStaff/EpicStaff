"""tables 0341 deletes the Python code no tool or node owns; owned code, binned owners' too, stays."""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [("tables", "0341_pythoncode_venv_set_null"), ("tools", "0006_remove_tool_filter_presets")]
AFTER = [("tables", "0342_delete_orphaned_python_code")]


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_only_code_without_an_owner_is_deleted():
    try:
        old_apps = _migrate(BEFORE)
        organization_model = old_apps.get_model("rbac", "Organization")
        python_code_model = old_apps.get_model("tables", "PythonCode")
        tool_model = old_apps.get_model("tools", "PythonCodeTool")
        graph_model = old_apps.get_model("tables", "Graph")
        node_model = old_apps.get_model("tables", "PythonNode")
        org = organization_model._base_manager.create(name="orphaned-code-migration")
        graph = graph_model._base_manager.create(name="Flow", org=org)

        tool_code = python_code_model._base_manager.create(code="def main(): return 1")
        tool_model._base_manager.create(python_code=tool_code, org=org, name="Live tool", description="")
        binned_node_code = python_code_model._base_manager.create(code="def main(): return 2")
        node_model._base_manager.create(
            graph=graph,
            python_code=binned_node_code,
            node_name="Binned node",
            active=False,
            soft_deleted_at=timezone.now(),
        )
        orphan = python_code_model._base_manager.create(code="def main(): return 3")

        new_apps = _migrate(AFTER)

        remaining = set(new_apps.get_model("tables", "PythonCode")._base_manager.values_list("pk", flat=True))
        assert tool_code.pk in remaining
        assert binned_node_code.pk in remaining
        assert orphan.pk not in remaining
    finally:
        _migrate_to_leaves()
