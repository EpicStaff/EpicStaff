"""tools 0006 removes saved tool filter presets and the profile default that pointed at one.

Every organization's presets are deleted with their table. A user's stored
`lists.tool_preset_id` is stripped, since the lists section now refuses that key; the
user's other list preferences and other sections stay as they were.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("tools", "0005_rename_storage_tools")]
PRESET_TABLE = "tables_toolfilterpreset"
STORED_PREFERENCES = {
    "with other list keys": {
        "lists": {"page_size": 20, "flow_preset_id": {"1": 4}, "tool_preset_id": {"1": 3}},
        "code": {"editor_font_size": 14},
    },
    "without a tool preset": {"lists": {"page_size": 30}, "general": {"chat_send_key": "enter"}},
    "nothing stored": {},
}
MIGRATED_PREFERENCES = {
    "with other list keys": {
        "lists": {"page_size": 20, "flow_preset_id": {"1": 4}},
        "code": {"editor_font_size": 14},
    },
    "without a tool preset": {"lists": {"page_size": 30}, "general": {"chat_send_key": "enter"}},
    "nothing stored": {},
}


def _removal_migration() -> tuple[str, str]:
    graph = MigrationExecutor(connection).loader.graph
    names = [name for app, name in graph.nodes if app == "tools" and name.startswith("0006_")]
    assert len(names) == 1, names
    return ("tools", names[0])


def _migrate(targets):
    MigrationExecutor(connection).migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


@pytest.mark.django_db(transaction=True)
def test_tool_presets_and_the_stored_tool_preset_default_are_removed():
    try:
        old_apps = _migrate(BEFORE)
        organization = old_apps.get_model("rbac", "Organization").objects.create(name="Presets org")
        users = old_apps.get_model("tables", "User").objects
        user_ids = {}
        for label, preferences in STORED_PREFERENCES.items():
            user = users.create(
                email=f"{label.replace(' ', '-')}@migration.test", password="!", preferences=preferences
            )
            user_ids[label] = user.pk
        old_apps.get_model("tools", "ToolFilterPreset").objects.create(
            org=organization, created_by_id=user_ids["with other list keys"], name="Mine"
        )

        new_apps = _migrate([_removal_migration()])

        stored = dict(
            new_apps.get_model("tables", "User")
            .objects.filter(pk__in=user_ids.values())
            .values_list("pk", "preferences")
        )
        assert {label: stored[pk] for label, pk in user_ids.items()} == MIGRATED_PREFERENCES
        assert PRESET_TABLE not in connection.introspection.table_names()
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
