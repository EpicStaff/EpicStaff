"""The tool models move from tables to tools without touching a row.

tools 0001, agents 0028 and tables 0327 change migration state only: the tables keep their
names, so every id, label and surface link stays as it is. tools 0002 relabels the content
types in place, so last-edit records and plugin ownership, which point at a content type id,
still find their tools. Migrating back reverses the relabel.
"""

from datetime import UTC, datetime

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from plugins.models.ownership import PluginOwnedResource
from tools.models import McpTool, PythonCodeTool

BEFORE = [
    ("tables", "0326_merge_20261217_1145"),
    ("agents", "0027_merge_20261216_1248"),
    ("rbac", "0020_organizationconfig_retention_timezone"),
    ("plugins", "0026_merge_market_and_sandbox_bindings"),
]
AFTER = [
    ("tables", "0327_move_tools_to_tools_app"),
    ("agents", "0028_tool_foreign_keys_to_tools"),
    ("tools", "0002_move_content_types_from_tables"),
]
MOVED_MODEL_NAMES = [
    "mcptool",
    "mcptoolfavorite",
    "pythoncodetool",
    "pythoncodetoolconfig",
    "pythoncodetoolfavorite",
    "toolfilterpreset",
]
EDITED_AT = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def _migrate_before():
    executor = MigrationExecutor(connection)
    executor.migrate([*BEFORE, ("tools", None)])
    return MigrationExecutor(connection).loader.project_state(BEFORE).apps


def _migrate_after():
    MigrationExecutor(connection).migrate(AFTER)
    return MigrationExecutor(connection).loader.project_state(AFTER).apps


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _seed(old_apps) -> dict:
    """Create the rows and return the ids `_stored_ids` must read back after every move."""
    organization = old_apps.get_model("rbac", "Organization").objects.create(name="Move Org")
    user = old_apps.get_model("tables", "User").objects.create(email="editor@migration.test", password="!")
    label = old_apps.get_model("tables", "Label").objects.create(org=organization, name="Move label", scope="tool")
    code = old_apps.get_model("tables", "PythonCode").objects.create(code="def main(): pass", entrypoint="main")
    python_tool = old_apps.get_model("tables", "PythonCodeTool").objects.create(
        org=organization, name="Move Python tool", description="", python_code=code
    )
    python_tool.labels.add(label)
    mcp_tool = old_apps.get_model("tables", "McpTool").objects.create(
        org=organization, name="Move MCP tool", transport="https://mcp.example.com/sse", tool_name="search"
    )
    mcp_tool.labels.add(label)
    favorite = old_apps.get_model("tables", "PythonCodeToolFavorite").objects.create(user=user, tool=python_tool)
    surface = old_apps.get_model("agents", "Surface").objects.create(org=organization, name="Move surface")
    surface_python_tool = old_apps.get_model("agents", "SurfacePythonTool").objects.create(
        surface=surface, python_tool=python_tool, mode="allow"
    )
    surface_mcp_tool = old_apps.get_model("agents", "SurfaceMcpTool").objects.create(
        surface=surface, mcp_tool=mcp_tool, mode="allow"
    )

    content_type_model = old_apps.get_model("contenttypes", "ContentType")
    content_types = {
        name: content_type_model.objects.get_or_create(app_label="tables", model=name)[0].pk
        for name in MOVED_MODEL_NAMES
    }
    last_edit = old_apps.get_model("rbac", "ResourceLastEdit").objects.create(
        content_type_id=content_types["mcptool"], object_id=mcp_tool.pk, edited_by=user, edited_at=EDITED_AT
    )
    owned = old_apps.get_model("plugins", "PluginOwnedResource").objects.create(
        org=organization,
        plugin_identifier="weather",
        content_type_id=content_types["pythoncodetool"],
        object_id=python_tool.pk,
    )
    return {
        "python_tools": [(python_tool.pk, code.pk, label.pk)],
        "mcp_tools": [(mcp_tool.pk, label.pk)],
        "favorites": [(favorite.pk, user.pk, python_tool.pk)],
        "surface_python_tools": [(surface_python_tool.pk, surface.pk, python_tool.pk)],
        "surface_mcp_tools": [(surface_mcp_tool.pk, surface.pk, mcp_tool.pk)],
        "last_edits": [(last_edit.pk, content_types["mcptool"], mcp_tool.pk)],
        "owned": [(owned.pk, content_types["pythoncodetool"], python_tool.pk)],
        "content_types": content_types,
    }


def _stored_ids(state_apps, tools_app_label: str) -> dict:
    def rows(app_label, model_name, *fields):
        return list(state_apps.get_model(app_label, model_name).objects.values_list("pk", *fields))

    content_types = state_apps.get_model("contenttypes", "ContentType").objects.filter(app_label=tools_app_label)
    return {
        "python_tools": rows(tools_app_label, "PythonCodeTool", "python_code", "labels"),
        "mcp_tools": rows(tools_app_label, "McpTool", "labels"),
        "favorites": rows(tools_app_label, "PythonCodeToolFavorite", "user", "tool"),
        "surface_python_tools": rows("agents", "SurfacePythonTool", "surface", "python_tool"),
        "surface_mcp_tools": rows("agents", "SurfaceMcpTool", "surface", "mcp_tool"),
        "last_edits": rows("rbac", "ResourceLastEdit", "content_type", "object_id"),
        "owned": rows("plugins", "PluginOwnedResource", "content_type", "object_id"),
        "content_types": dict(content_types.filter(model__in=MOVED_MODEL_NAMES).values_list("model", "pk")),
    }


def _content_type_app_labels(state_apps) -> set[str]:
    rows = state_apps.get_model("contenttypes", "ContentType").objects.filter(model__in=MOVED_MODEL_NAMES)
    return set(rows.values_list("app_label", flat=True))


@pytest.mark.django_db(transaction=True)
def test_tools_keep_their_rows_links_and_content_types_across_the_move():
    try:
        old_apps = _migrate_before()
        seeded = _seed(old_apps)
        # What post_migrate leaves behind when a migrate stops before the relabel: an empty
        # row under the new label, which must not displace the row the records point at.
        old_apps.get_model("contenttypes", "ContentType").objects.create(app_label="tools", model="pythoncodetool")

        new_apps = _migrate_after()
        ContentType.objects.clear_cache()
        assert _stored_ids(new_apps, "tools") == seeded
        assert _content_type_app_labels(new_apps) == {"tools"}

        last_edit = McpTool.objects.get().last_edits.get()
        assert (last_edit.edited_by.email, last_edit.edited_at) == ("editor@migration.test", EDITED_AT)
        owned = PluginOwnedResource.objects.get(content_type=ContentType.objects.get_for_model(PythonCodeTool))
        assert (owned.plugin_identifier, owned.object_id) == ("weather", PythonCodeTool.objects.get().pk)

        reverted_apps = _migrate_before()
        assert _stored_ids(reverted_apps, "tables") == seeded
        assert _content_type_app_labels(reverted_apps) == {"tables"}
    finally:
        ContentType.objects.clear_cache()
        _migrate_to_leaves()
