"""tools 0007 removes the per-tool configs: their table and their content type.

The tools the configs belonged to stay. A content type left behind would point at a model
that no longer exists.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("tools", "0006_remove_tool_filter_presets")]
CONFIG_TABLE = "tables_pythoncodetoolconfig"


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    leaves = executor.loader.graph.leaf_nodes()
    executor.migrate(leaves)
    return MigrationExecutor(connection).loader.project_state(leaves).apps


@pytest.mark.django_db(transaction=True)
def test_tool_configs_go_with_their_table_and_content_type_and_the_tool_stays():
    try:
        MigrationExecutor(connection).migrate(BEFORE)
        old_apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps
        organization = old_apps.get_model("rbac", "Organization").objects.create(name="Configs org")
        code = old_apps.get_model("tables", "PythonCode").objects.create(code="def main(): pass", entrypoint="main")
        tool = old_apps.get_model("tools", "PythonCodeTool").objects.create(
            org=organization, name="Configured tool", description="", python_code=code
        )
        old_apps.get_model("tools", "PythonCodeToolConfig").objects.create(
            org=organization, tool=tool, name="production", configuration={"api_key": "sk-1"}
        )
        content_type = {"app_label": "tools", "model": "pythoncodetoolconfig"}
        old_apps.get_model("contenttypes", "ContentType").objects.get_or_create(**content_type)

        new_apps = _migrate_to_leaves()

        assert CONFIG_TABLE not in connection.introspection.table_names()
        assert not new_apps.get_model("contenttypes", "ContentType").objects.filter(**content_type).exists()
        assert new_apps.get_model("tools", "PythonCodeTool").objects.filter(pk=tool.pk).exists()
    finally:
        _migrate_to_leaves()
