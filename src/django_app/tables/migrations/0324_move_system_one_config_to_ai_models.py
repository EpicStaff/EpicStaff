"""Repoint the decision-table prompt at ai_models.SystemOneConfig and drop the model from tables state."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ai_models', '0016_systemoneconfig'),
        ('tables', '0323_clear_email_of_deleted_users_from_session_principals'),
    ]

    operations = [
        # State only: ai_models owns the same table now, so neither the table nor its
        # constraints may be dropped or altered.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name='classificationdecisiontableprompt',
                    name='system_one_config',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='cdt_prompts', to='ai_models.systemoneconfig'),
                ),
                migrations.DeleteModel(
                    name='SystemOneConfig',
                ),
            ],
        ),
    ]
