"""Let a webhook trigger limit who may send to it.

Every existing trigger, live or binned, gets `source_mode = 'any'` and no entries, which is
how every trigger behaved before. The column defaults fill the existing rows; no row is
read. Reversing drops both columns.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tables", "0301_webhook_trigger_public_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="webhooktrigger",
            name="source_mode",
            field=models.CharField(
                choices=[("any", "Any"), ("list", "List")],
                default="any",
                max_length=8,
            ),
        ),
        migrations.AddField(
            model_name="webhooktrigger",
            name="allowed_source_cidrs",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
