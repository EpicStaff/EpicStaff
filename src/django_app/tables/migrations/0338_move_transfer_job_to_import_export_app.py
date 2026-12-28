"""Drop TransferJob from tables state; the import_export app owns the same table now."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('import_export', '0001_initial'),
        ('tables', '0337_move_knowledge_models_to_knowledge_app'),
    ]

    operations = [
        # State only: import_export owns the same table now, so it may not be dropped.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.DeleteModel(
                    name='TransferJob',
                ),
            ],
            database_operations=[],
        ),
    ]
