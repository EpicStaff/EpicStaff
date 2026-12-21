from django.db import migrations, models


class Migration(migrations.Migration):
    """Let an organization limit its decision models; existing limits allow all of them."""

    dependencies = [
        ("ai_models", "0017_move_decision_config_content_type"),
    ]

    operations = [
        migrations.AddField(
            model_name="organizationmodelpolicy",
            name="enabled_decision_models",
            field=models.JSONField(blank=True, default=None, null=True),
        ),
        migrations.AddField(
            model_name="organizationmodelpolicy",
            name="decision_llm_allowed",
            field=models.BooleanField(default=True),
        ),
    ]
