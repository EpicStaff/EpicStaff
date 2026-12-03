import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("ai_models", "0007_alter_llmconfig_timeout"),
        ("tables", "0301_deactivate_unschedulable_schedule_triggers"),
    ]

    operations = [
        migrations.AddField(
            model_name="classificationdecisiontablenode",
            name="fallback_llm_config",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="cdt_nodes_as_fallback",
                to="ai_models.llmconfig",
            ),
        ),
    ]
