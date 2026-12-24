from django.db import migrations

REMOVED_PREFERENCE_KEY = "tool_preset_id"


def remove_tool_preset_preference(apps, schema_editor) -> None:
    """Drop the tool list's default preset from every user's list preferences, keeping the rest."""
    users = apps.get_model("tables", "User").objects.filter(
        preferences__lists__has_key=REMOVED_PREFERENCE_KEY
    )
    for user in users.iterator():
        del user.preferences["lists"][REMOVED_PREFERENCE_KEY]
        user.save(update_fields=["preferences"])


def delete_content_type_of_deleted_model(apps, schema_editor) -> None:
    """Delete the content type of the deleted model; its `auth` permissions cascade."""
    apps.get_model("contenttypes", "ContentType").objects.filter(
        app_label="tools", model="toolfilterpreset"
    ).delete()


class Migration(migrations.Migration):
    """Delete the saved tool filter presets and the preference naming the one a list opens with.

    The tool list no longer has filter presets. Reversing recreates the empty table; neither
    the presets nor the preference keys are restored.
    """

    dependencies = [
        ("tools", "0005_rename_storage_tools"),
        ("tables", "0329_builtin_tool_labels"),
    ]

    operations = [
        migrations.RunPython(remove_tool_preset_preference, reverse_code=migrations.RunPython.noop),
        migrations.DeleteModel(name="ToolFilterPreset"),
        migrations.RunPython(
            delete_content_type_of_deleted_model, reverse_code=migrations.RunPython.noop
        ),
    ]
