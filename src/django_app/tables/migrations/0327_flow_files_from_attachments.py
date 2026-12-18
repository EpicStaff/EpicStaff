"""Give every machine the file access it had through flow attachments and node boxes.

The rules are in `_flow_files_conversion`. Backward does nothing: the migration cannot tell
an action or pick it wrote from the same one a person saved afterwards, so removing it
could take away access that was meant. The boxes stay until the migration that removes
them. It reads agents' surfaces, so it runs after the newest `agents` migration.
"""

from django.db import migrations

from tables.migrations._flow_files_conversion import convert_attachments_to_flow_files


def give_machines_the_file_access_they_had(apps, schema_editor):
    convert_attachments_to_flow_files(apps)


class Migration(migrations.Migration):
    dependencies = [
        ("tables", "0326_graph_storage_file_permission"),
        ("agents", "0025_remove_agentdefinition_prompt_caching_enabled"),
    ]

    operations = [
        migrations.RunPython(give_machines_the_file_access_they_had, migrations.RunPython.noop),
    ]
