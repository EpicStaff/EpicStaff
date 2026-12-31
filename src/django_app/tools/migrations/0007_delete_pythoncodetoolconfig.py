from django.db import migrations


def delete_content_type_of_deleted_model(apps, schema_editor) -> None:
    """Delete the content type of the deleted model; its `auth` permissions cascade."""
    apps.get_model("contenttypes", "ContentType").objects.filter(
        app_label="tools", model="pythoncodetoolconfig"
    ).delete()


class Migration(migrations.Migration):
    """Delete the saved configurations of python tools, with every row.

    The tables that linked a configuration to an agent or a task are already gone, so no run
    reads one: a run takes its settings from the surface's connection to the tool. The rows
    are not copied there, because nothing says which connection a configuration belonged to.
    Reversing recreates the empty table; the configurations are not restored.
    """

    dependencies = [
        ("tools", "0006_remove_tool_filter_presets"),
        # Drops the tables with a foreign key to this one, so it must run first, and a
        # reverse must recreate this table before them.
        ("tables", "0327_delete_crewai_models"),
    ]

    operations = [
        migrations.DeleteModel(name="PythonCodeToolConfig"),
        migrations.RunPython(
            delete_content_type_of_deleted_model, reverse_code=migrations.RunPython.noop
        ),
    ]
