"""Give every machine the file access it had through flow attachments and node flags.

The rules are in `_machine_file_access_conversion`. Backward does nothing: the migration
cannot tell a row it wrote from the same row a person saved afterwards, so removing it
could take away access that was meant. Flow attachments and node flags stay until the
migration that drops them.
"""

from django.db import migrations

from tables.migrations._machine_file_access_conversion import convert_attachments_and_flags


def give_machines_the_file_access_they_had(apps, schema_editor):
    convert_attachments_and_flags(apps)


class Migration(migrations.Migration):
    dependencies = [
        ("tables", "0309_node_storage_access_lists"),
        ("agents", "0020_surface_python_tool_connections"),
    ]

    operations = [
        migrations.RunPython(give_machines_the_file_access_they_had, migrations.RunPython.noop),
    ]
