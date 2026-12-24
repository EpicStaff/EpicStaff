from django.db import migrations

DELETED_MODEL_NAMES = ("pythoncodetoolfavorite", "mcptoolfavorite")


def delete_content_types_of_deleted_models(apps, schema_editor) -> None:
    """Delete the content types of the deleted models; their `auth` permissions cascade."""
    apps.get_model("contenttypes", "ContentType").objects.filter(
        app_label="tools", model__in=DELETED_MODEL_NAMES
    ).delete()


class Migration(migrations.Migration):
    """Delete the per-user tool favorites and their keys in saved tool filter presets.

    Labels replace them. Reversing recreates the empty tables; neither the favorites nor the
    preset keys are restored.
    """

    dependencies = [
        ("tools", "0002_move_content_types_from_tables"),
    ]

    operations = [
        migrations.DeleteModel(name="McpToolFavorite"),
        migrations.DeleteModel(name="PythonCodeToolFavorite"),
        # The preset validator rejects unknown keys, so a leftover would fail the next save.
        migrations.RunSQL(
            sql="""
                UPDATE tables_toolfilterpreset
                SET filter_body = filter_body - ARRAY['showFavoriteOnly', 'showNotFavoriteOnly']
                WHERE filter_body ?| ARRAY['showFavoriteOnly', 'showNotFavoriteOnly']
            """,
            reverse_sql=migrations.RunSQL.noop,
        ),
        migrations.RunPython(
            delete_content_types_of_deleted_models,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
