from django.db import migrations, models


class Migration(migrations.Migration):
    """Give agents and shared surfaces many labels; the single `group` goes in 0026."""

    dependencies = [
        ('agents', '0023_agentdefinition_use_default_llm_config'),
        ('tables', '0321_label_surface_scope'),
    ]

    operations = [
        migrations.AddField(
            model_name='agentdefinition',
            name='labels',
            field=models.ManyToManyField(blank=True, help_text="Agent-scope labels of this agent, from the agent's own organization.", limit_choices_to={'scope': 'agent'}, related_name='agent_definitions', to='tables.label'),
        ),
        migrations.AddField(
            model_name='surface',
            name='labels',
            field=models.ManyToManyField(blank=True, help_text='Surface-scope labels of this surface. Only shared surfaces (no owner_agent) carry labels.', limit_choices_to={'scope': 'surface'}, related_name='surfaces', to='tables.label'),
        ),
    ]
