"""Repoint the tables foreign keys at the tools app models and drop the moved models from tables state."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('agents', '0028_tool_foreign_keys_to_tools'),
        ('tables', '0326_merge_20261217_1145'),
        ('tools', '0001_initial'),
    ]

    operations = [
        # State only: the tools app owns the same tables now, so neither the tables nor their
        # constraints may be dropped or altered.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField(
                    model_name='mcptool',
                    name='auth_secret',
                ),
                migrations.RemoveField(
                    model_name='mcptool',
                    name='created_by',
                ),
                migrations.RemoveField(
                    model_name='mcptool',
                    name='labels',
                ),
                migrations.RemoveField(
                    model_name='mcptool',
                    name='org',
                ),
                migrations.RemoveField(
                    model_name='mcptoolfavorite',
                    name='tool',
                ),
                migrations.AlterField(
                    model_name='agentmcptools',
                    name='mcptool',
                    field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='tools.mcptool'),
                ),
                migrations.AlterField(
                    model_name='taskmcptools',
                    name='tool',
                    field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='tools.mcptool'),
                ),
                migrations.RemoveField(
                    model_name='mcptoolfavorite',
                    name='user',
                ),
                migrations.RemoveField(
                    model_name='pythoncodetool',
                    name='created_by',
                ),
                migrations.RemoveField(
                    model_name='pythoncodetool',
                    name='labels',
                ),
                migrations.RemoveField(
                    model_name='pythoncodetool',
                    name='org',
                ),
                migrations.RemoveField(
                    model_name='pythoncodetool',
                    name='python_code',
                ),
                migrations.AlterField(
                    model_name='agentpythoncodetools',
                    name='pythoncodetool',
                    field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='tools.pythoncodetool'),
                ),
                migrations.RemoveField(
                    model_name='pythoncodetoolconfig',
                    name='tool',
                ),
                migrations.RemoveField(
                    model_name='pythoncodetoolfavorite',
                    name='tool',
                ),
                migrations.AlterField(
                    model_name='taskpythoncodetools',
                    name='tool',
                    field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='tools.pythoncodetool'),
                ),
                migrations.AlterUniqueTogether(
                    name='pythoncodetoolconfig',
                    unique_together=None,
                ),
                migrations.RemoveField(
                    model_name='pythoncodetoolconfig',
                    name='created_by',
                ),
                migrations.RemoveField(
                    model_name='pythoncodetoolconfig',
                    name='org',
                ),
                migrations.AlterField(
                    model_name='taskpythoncodetoolconfigs',
                    name='tool',
                    field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='tools.pythoncodetoolconfig'),
                ),
                migrations.AlterField(
                    model_name='agentpythoncodetoolconfigs',
                    name='pythoncodetoolconfig',
                    field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='tools.pythoncodetoolconfig'),
                ),
                migrations.RemoveField(
                    model_name='pythoncodetoolfavorite',
                    name='user',
                ),
                migrations.RemoveField(
                    model_name='toolfilterpreset',
                    name='created_by',
                ),
                migrations.RemoveField(
                    model_name='toolfilterpreset',
                    name='org',
                ),
                migrations.DeleteModel(
                    name='McpTool',
                ),
                migrations.DeleteModel(
                    name='McpToolFavorite',
                ),
                migrations.DeleteModel(
                    name='PythonCodeTool',
                ),
                migrations.DeleteModel(
                    name='PythonCodeToolConfig',
                ),
                migrations.DeleteModel(
                    name='PythonCodeToolFavorite',
                ),
                migrations.DeleteModel(
                    name='ToolFilterPreset',
                ),
            ],
        ),
    ]
