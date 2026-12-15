from django.db import migrations

DELETED_MODEL_NAMES = (
    "realtimeagent",
    "defaultrealtimeagentconfig",
    "realtimeconfig",
    "realtimetranscriptionconfig",
    "realtimemodel",
    "realtimetranscriptionmodel",
    "realtimeconfigtag",
    "realtimetranscriptionconfigtag",
)


def delete_generic_rows_of_deleted_models(apps, schema_editor) -> None:
    """Delete the rows that point at the deleted models' content types, then those types.

    Last edits and plugin ownership name a resource by content type and id; once the model
    is gone, a listing or a purge that follows them would reach a model that no longer
    exists. Deleting the content types also removes their `auth` permissions (cascade).
    """
    content_type_model = apps.get_model("contenttypes", "ContentType")
    content_type_ids = list(
        content_type_model._base_manager.filter(
            app_label="tables", model__in=DELETED_MODEL_NAMES
        ).values_list("id", flat=True)
    )
    if not content_type_ids:
        return
    apps.get_model("rbac", "ResourceLastEdit")._base_manager.filter(
        content_type_id__in=content_type_ids
    ).delete()
    apps.get_model("plugins", "PluginOwnedResource")._base_manager.filter(
        content_type_id__in=content_type_ids
    ).delete()
    content_type_model._base_manager.filter(id__in=content_type_ids).delete()


class Migration(migrations.Migration):
    """Delete the deprecated realtime models and every link to them.

    The legacy staff realtime agent, its singleton defaults, and the generic realtime
    model/config registry with its two tag tables. The live voice models
    (`OpenAIRealtimeConfig`, `ElevenLabsRealtimeConfig`, `GeminiRealtimeConfig`,
    `RealtimeAgentDefinition`, ...) are not touched. Reversing recreates the empty tables
    and columns; the deleted rows are not restored.
    """

    dependencies = [
        ("tables", "0320_scheduletriggernode_missed_run_at"),
        ("ai_models", "0015_drop_default_voice_configs"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("rbac", "0005_release_authorship_of_non_members"),
        ("plugins", "0004_service_accounts_hooks_ownership_activity"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="realtimechannel",
            name="realtime_agent",
        ),
        migrations.RemoveField(
            model_name="realtimeagentchat",
            name="rt_agent",
        ),
        migrations.DeleteModel(
            name="RealtimeAgent",
        ),
        migrations.DeleteModel(
            name="DefaultRealtimeAgentConfig",
        ),
        migrations.DeleteModel(
            name="RealtimeConfig",
        ),
        migrations.DeleteModel(
            name="RealtimeTranscriptionConfig",
        ),
        migrations.DeleteModel(
            name="RealtimeModel",
        ),
        migrations.DeleteModel(
            name="RealtimeTranscriptionModel",
        ),
        migrations.DeleteModel(
            name="RealtimeConfigTag",
        ),
        migrations.DeleteModel(
            name="RealtimeTranscriptionConfigTag",
        ),
        migrations.RunPython(
            delete_generic_rows_of_deleted_models,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
