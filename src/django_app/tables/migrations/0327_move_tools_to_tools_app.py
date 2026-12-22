"""Repoint the tables foreign keys at the tools app models and drop the moved models from tables state."""

import django.db.models.deletion
from django.db import migrations, models


class RepointCrewToolLink(migrations.AlterField):
    """Repoint a crew link at a tools model, unless `0327_delete_crewai_models` deleted it first.

    The two 0327 migrations are siblings and neither may depend on the other: each is already
    applied without the other on some databases. Skipping keeps this migration valid in either
    order; it is state only, so no database operation is skipped.
    """

    def state_forwards(self, app_label, state):
        if (app_label, self.model_name_lower) in state.models:
            super().state_forwards(app_label, state)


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
                RepointCrewToolLink(
                    model_name='agentmcptools',
                    name='mcptool',
                    field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='tools.mcptool'),
                ),
                RepointCrewToolLink(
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
                RepointCrewToolLink(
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
                RepointCrewToolLink(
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
                RepointCrewToolLink(
                    model_name='taskpythoncodetoolconfigs',
                    name='tool',
                    field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='tools.pythoncodetoolconfig'),
                ),
                RepointCrewToolLink(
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
