"""Give every webhook trigger an Online / Offline switch.

Every existing trigger, live or binned, becomes Online (`is_enabled = true`), which is how
every trigger behaved before. The column default fills the existing rows; no row is read.
Reversing drops the column.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tables", "0302_webhook_trigger_allowed_senders"),
    ]

    operations = [
        migrations.AddField(
            model_name="webhooktrigger",
            name="is_enabled",
            field=models.BooleanField(default=True),
        ),
    ]
