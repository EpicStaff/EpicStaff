"""Repoint the temporary storage account's chat link at the realtime app's model."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('realtime', '0001_initial'),
        ('storage_credentials', '0002_session_accounts'),
    ]

    operations = [
        # State only: the referenced table is unchanged, so its foreign key stays as it is.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name='temporarystorageaccount',
                    name='realtime_agent_chat',
                    field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, to='realtime.realtimeagentchat'),
                ),
            ],
        ),
    ]
