"""Repoint the surface knowledge links at the knowledge app's collection model."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('agents', '0028_tool_foreign_keys_to_tools'),
        ('knowledge', '0001_initial'),
    ]

    operations = [
        # State only: the referenced table is unchanged, so its foreign keys stay as they are.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name='agentinlinesurfaceknowledge',
                    name='collection',
                    field=models.ForeignKey(help_text='SourceCollection available within this surface.', on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='knowledge.sourcecollection'),
                ),
                migrations.AlterField(
                    model_name='inlinesurfaceknowledge',
                    name='collection',
                    field=models.ForeignKey(help_text='SourceCollection available within this surface.', on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='knowledge.sourcecollection'),
                ),
                migrations.AlterField(
                    model_name='surfaceknowledge',
                    name='collection',
                    field=models.ForeignKey(help_text='SourceCollection available within this surface.', on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='knowledge.sourcecollection'),
                ),
            ],
            database_operations=[],
        ),
    ]
