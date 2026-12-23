"""Point the surface tool foreign keys at the tools app models in migration state only."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('agents', '0027_merge_20261216_1248'),
        ('tools', '0001_initial'),
    ]

    operations = [
        # State only: the referenced tables are unchanged, so the database constraints stay as they are.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name='agentinlinesurfacemcptool',
                    name='mcp_tool',
                    field=models.ForeignKey(help_text='McpTool being allowed or denied on this surface.', on_delete=django.db.models.deletion.CASCADE, related_name='+', to='tools.mcptool'),
                ),
                migrations.AlterField(
                    model_name='agentinlinesurfacepythontool',
                    name='python_tool',
                    field=models.ForeignKey(help_text='PythonCodeTool being allowed or denied on this surface.', on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='tools.pythoncodetool'),
                ),
                migrations.AlterField(
                    model_name='inlinesurfacemcptool',
                    name='mcp_tool',
                    field=models.ForeignKey(help_text='McpTool being allowed or denied on this surface.', on_delete=django.db.models.deletion.CASCADE, related_name='+', to='tools.mcptool'),
                ),
                migrations.AlterField(
                    model_name='inlinesurfacepythontool',
                    name='python_tool',
                    field=models.ForeignKey(help_text='PythonCodeTool being allowed or denied on this surface.', on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='tools.pythoncodetool'),
                ),
                migrations.AlterField(
                    model_name='surfacemcptool',
                    name='mcp_tool',
                    field=models.ForeignKey(help_text='McpTool being allowed or denied on this surface.', on_delete=django.db.models.deletion.CASCADE, related_name='+', to='tools.mcptool'),
                ),
                migrations.AlterField(
                    model_name='surfacepythontool',
                    name='python_tool',
                    field=models.ForeignKey(help_text='PythonCodeTool being allowed or denied on this surface.', on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='tools.pythoncodetool'),
                ),
            ],
        ),
    ]
