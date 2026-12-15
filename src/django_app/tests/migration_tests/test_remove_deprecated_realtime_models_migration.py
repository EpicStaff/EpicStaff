"""The deprecated realtime models are dropped from the database.

ai_models 0015 drops the two default-model voice fields; tables 0321, which runs after it,
drops the channel's legacy `realtime_agent` column and the eight deprecated models' tables,
then deletes the generic rows (last edits and plugin ownership) that pointed at their
content types, and the content types themselves. Live voice configs and channels are not touched.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [
    ("tables", "0320_scheduletriggernode_missed_run_at"),
    ("ai_models", "0014_llmconfig_cache_prices"),
]
DROP_DEFAULT_VOICE_CONFIGS = ("ai_models", "0015_drop_default_voice_configs")
AFTER = [("tables", "0321_remove_deprecated_realtime_models")]

DROPPED_TABLES = {
    "realtime_agent",
    "default_realtime_agent_config",
    "tables_realtimemodel",
    "tables_realtimeconfig",
    "tables_realtimeconfig_tags",
    "tables_realtimeconfigtag",
    "tables_realtimetranscriptionmodel",
    "tables_realtimetranscriptionconfig",
    "tables_realtimetranscriptionconfig_tags",
    "tables_realtimetranscriptionconfigtag",
}
DROPPED_DEFAULT_MODELS_COLUMNS = {"voice_llm_config_id", "transcription_llm_config_id"}
DELETED_MODEL_NAMES = {
    "realtimeagent",
    "defaultrealtimeagentconfig",
    "realtimemodel",
    "realtimeconfig",
    "realtimetranscriptionmodel",
    "realtimetranscriptionconfig",
    "realtimeconfigtag",
    "realtimetranscriptionconfigtag",
}


def _before_targets():
    """BEFORE, plus the plugins app as it is now: the drop deletes plugin ownership rows,
    so their table must be in the state the rows are seeded through. No plugins migration
    depends on `tables`, so this unapplies none of them."""
    graph = MigrationExecutor(connection).loader.graph
    return [*BEFORE, *graph.leaf_nodes("plugins")]


def _migrate(targets):
    MigrationExecutor(connection).migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _table_names() -> set[str]:
    with connection.cursor() as cursor:
        return set(connection.introspection.table_names(cursor))


def _columns(table: str) -> set[str]:
    with connection.cursor() as cursor:
        return {
            column.name for column in connection.introspection.get_table_description(cursor, table)
        }


def _last_edit(apps, model_name: str, object_id: int) -> int:
    content_type, _ = apps.get_model("contenttypes", "ContentType")._base_manager.get_or_create(
        app_label="tables", model=model_name
    )
    return (
        apps.get_model("rbac", "ResourceLastEdit")
        ._base_manager.create(
            content_type=content_type, object_id=object_id, edited_at=timezone.now()
        )
        .pk
    )


def _plugin_owned(apps, organization, model_name: str, object_id: int) -> int:
    content_type, _ = apps.get_model("contenttypes", "ContentType")._base_manager.get_or_create(
        app_label="tables", model=model_name
    )
    return (
        apps.get_model("plugins", "PluginOwnedResource")
        ._base_manager.create(
            org_id=organization.pk,
            plugin_identifier="deprecated-realtime",
            content_type=content_type,
            object_id=object_id,
        )
        .pk
    )


def _seed(old_apps) -> dict:
    """Deprecated rows linked the way old installs link them, plus live rows beside them."""
    organization = old_apps.get_model("rbac", "Organization")._base_manager.create(
        name="Deprecated realtime"
    )
    staff_agent = old_apps.get_model("tables", "Agent")._base_manager.create(
        org=organization, role="r", goal="g", backstory="b"
    )
    realtime_agent = old_apps.get_model("tables", "RealtimeAgent")._base_manager.create(
        agent=staff_agent
    )
    provider = old_apps.get_model("ai_models", "Provider")._base_manager.create(
        name="deprecated-realtime-provider"
    )
    realtime_model = old_apps.get_model("tables", "RealtimeModel")._base_manager.create(
        org=organization, name="gpt-4o-realtime-preview", provider=provider, is_custom=True
    )
    legacy_config = old_apps.get_model("tables", "RealtimeConfig")._base_manager.create(
        org=organization, custom_name="legacy voice", realtime_model=realtime_model
    )
    default_models = old_apps.get_model("ai_models", "DefaultModels")._base_manager.create(
        org=organization, voice_llm_config=legacy_config
    )
    for model_name in DELETED_MODEL_NAMES:
        old_apps.get_model("contenttypes", "ContentType")._base_manager.get_or_create(
            app_label="tables", model=model_name
        )
    live_config = old_apps.get_model("tables", "OpenAIRealtimeConfig")._base_manager.create(
        org=organization, custom_name="live voice", model_name="gpt-realtime-1.5"
    )
    live_channel = old_apps.get_model("tables", "RealtimeChannel")._base_manager.create(
        org=organization, name="live channel", realtime_agent=realtime_agent
    )
    return {
        "organization": organization.pk,
        "default_models": default_models.pk,
        "legacy_last_edit": _last_edit(old_apps, "realtimeconfig", legacy_config.pk),
        "live_last_edit": _last_edit(old_apps, "openairealtimeconfig", live_config.pk),
        "legacy_plugin_owned": _plugin_owned(
            old_apps, organization, "realtimeconfig", legacy_config.pk
        ),
        "live_plugin_owned": _plugin_owned(
            old_apps, organization, "openairealtimeconfig", live_config.pk
        ),
        "live_config": live_config.pk,
        "live_channel": live_channel.pk,
        "live_channel_token": live_channel.token,
    }


@pytest.mark.django_db(transaction=True)
def test_drop_removes_the_deprecated_data_and_keeps_the_live_rows():
    try:
        seeded = _seed(_migrate(_before_targets()))
        # The names below are the real ones: they exist before the drop.
        assert DROPPED_TABLES <= _table_names()
        assert "realtime_agent_id" in _columns("realtime_channel")
        assert DROPPED_DEFAULT_MODELS_COLUMNS <= _columns("tables_defaultmodels")
        graph_nodes = MigrationExecutor(connection).loader.graph.nodes
        assert DROP_DEFAULT_VOICE_CONFIGS in graph_nodes, "the ai_models drop migration is missing"
        assert AFTER[0] in graph_nodes, "the tables drop migration is missing"

        new_apps = _migrate(AFTER)

        assert DROPPED_TABLES.isdisjoint(_table_names())
        assert "realtime_agent_id" not in _columns("realtime_channel")
        assert DROPPED_DEFAULT_MODELS_COLUMNS.isdisjoint(_columns("tables_defaultmodels"))
        content_type_model = new_apps.get_model("contenttypes", "ContentType")
        assert not content_type_model._base_manager.filter(
            app_label="tables", model__in=DELETED_MODEL_NAMES
        ).exists()
        last_edit_model = new_apps.get_model("rbac", "ResourceLastEdit")
        assert not last_edit_model._base_manager.filter(pk=seeded["legacy_last_edit"]).exists()
        assert last_edit_model._base_manager.filter(pk=seeded["live_last_edit"]).exists()
        plugin_owned_model = new_apps.get_model("plugins", "PluginOwnedResource")
        assert not plugin_owned_model._base_manager.filter(
            pk=seeded["legacy_plugin_owned"]
        ).exists()
        assert plugin_owned_model._base_manager.filter(pk=seeded["live_plugin_owned"]).exists()

        live_config = new_apps.get_model("tables", "OpenAIRealtimeConfig")._base_manager.get(
            pk=seeded["live_config"]
        )
        assert (live_config.org_id, live_config.custom_name, live_config.model_name) == (
            seeded["organization"],
            "live voice",
            "gpt-realtime-1.5",
        )
        live_channel = new_apps.get_model("tables", "RealtimeChannel")._base_manager.get(
            pk=seeded["live_channel"]
        )
        assert (live_channel.org_id, live_channel.name, live_channel.token) == (
            seeded["organization"],
            "live channel",
            seeded["live_channel_token"],
        )
        assert (
            new_apps.get_model("ai_models", "DefaultModels")
            ._base_manager.filter(pk=seeded["default_models"])
            .exists()
        )
    finally:
        _migrate_to_leaves()
