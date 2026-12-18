from django.db import migrations, models


class Migration(migrations.Migration):
    """Let a System One config use any decision provider of the model catalog."""

    dependencies = [
        ("ai_models", "0018_organizationmodelpolicy_system_one"),
    ]

    operations = [
        migrations.AddField(
            model_name="systemoneconfig",
            name="connection",
            field=models.JSONField(blank=True, db_default={}, default=dict),
        ),
        migrations.AlterField(
            model_name="systemoneconfig",
            name="provider",
            field=models.CharField(blank=True, max_length=32),
        ),
        migrations.AlterField(
            model_name="systemoneconfig",
            name="model_name",
            field=models.CharField(blank=True, max_length=255, null=True),
        ),
        # Looser than the rule it replaces, so every existing row passes: each has the
        # empty connection added above.
        migrations.RemoveConstraint(
            model_name="systemoneconfig",
            name="systemoneconfig_provider_fields",
        ),
        migrations.AddConstraint(
            model_name="systemoneconfig",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(~models.Q(provider="llm"), llm_config__isnull=True)
                    | models.Q(
                        provider="llm",
                        model_name__isnull=True,
                        api_key_secret__isnull=True,
                        connection={},
                    )
                ),
                name="systemoneconfig_provider_fields",
            ),
        ),
    ]
