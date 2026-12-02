"""Let a Knowledge node go on when its knowledge search fails.

Every existing Knowledge node, live or binned, gets `continue_on_search_error = false`, so a
failed search still fails the run, which is how every node behaved before. The column default
fills the existing rows; no row is read. Reversing drops the column.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tables", "0306_webhook_trigger_is_enabled"),
    ]

    operations = [
        migrations.AddField(
            model_name="knowledgenode",
            name="continue_on_search_error",
            field=models.BooleanField(default=False),
        ),
    ]
