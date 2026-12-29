"""tools 0003 drops tool favorites and their keys from saved tool filter presets.

The preset validator rejects unknown keys, so a key left behind would make the preset
impossible to save again; the rest of each preset must stay as its author left it.
"""

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("tools", "0002_move_content_types_from_tables")]
AFTER = [("tools", "0003_remove_tool_favorites")]
FAVORITE_TABLES = {"tables_pythoncodetoolfavorite", "tables_mcptoolfavorite"}
SAVED_BODIES = {
    "both keys": {"showFavoriteOnly": True, "showNotFavoriteOnly": False, "sortOrder": "name"},
    "one key": {"showNotFavoriteOnly": True, "includedLabelIds": [1, 2]},
    "no keys": {"unusedOnly": True, "includedToolIds": None},
}
MIGRATED_BODIES = {
    "both keys": {"sortOrder": "name"},
    "one key": {"includedLabelIds": [1, 2]},
    "no keys": {"unusedOnly": True, "includedToolIds": None},
}


def _migrate(targets):
    MigrationExecutor(connection).migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _preset_bodies(apps) -> dict:
    return dict(apps.get_model("tools", "ToolFilterPreset").objects.values_list("name", "filter_body"))


def _favorite_tables() -> set[str]:
    return FAVORITE_TABLES & set(connection.introspection.table_names())


@pytest.mark.django_db(transaction=True)
def test_favorites_go_and_presets_keep_their_other_filters():
    try:
        old_apps = _migrate(BEFORE)
        organization = old_apps.get_model("rbac", "Organization").objects.create(name="Favorites org")
        user = old_apps.get_model("tables", "User").objects.create(email="favorites@migration.test", password="!")
        for name, filter_body in SAVED_BODIES.items():
            old_apps.get_model("tools", "ToolFilterPreset").objects.create(
                org=organization, created_by=user, name=name, filter_body=filter_body
            )
        mcp_tool = old_apps.get_model("tools", "McpTool").objects.create(
            org=organization, name="Liked tool", transport="https://mcp.example.com/sse", tool_name="search"
        )
        old_apps.get_model("tools", "McpToolFavorite").objects.create(user=user, tool=mcp_tool)
        content_types = old_apps.get_model("contenttypes", "ContentType").objects
        for model_name in ("mcptool", "mcptoolfavorite", "pythoncodetoolfavorite"):
            content_types.get_or_create(app_label="tools", model=model_name)

        new_apps = _migrate(AFTER)

        assert _preset_bodies(new_apps) == MIGRATED_BODIES
        assert new_apps.get_model("tools", "McpTool").objects.filter(pk=mcp_tool.pk).exists()
        assert _favorite_tables() == set()
        kept_content_types = new_apps.get_model("contenttypes", "ContentType").objects.filter(
            app_label="tools", model__in=["mcptool", "mcptoolfavorite", "pythoncodetoolfavorite"]
        )
        assert list(kept_content_types.values_list("model", flat=True)) == ["mcptool"]

        reverted_apps = _migrate(BEFORE)

        assert _favorite_tables() == FAVORITE_TABLES
        assert not reverted_apps.get_model("tools", "McpToolFavorite").objects.exists()
        assert _preset_bodies(reverted_apps) == MIGRATED_BODIES
    finally:
        ContentType.objects.clear_cache()
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
