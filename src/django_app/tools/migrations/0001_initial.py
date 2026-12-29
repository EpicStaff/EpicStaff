"""Take over the tool models from tables in migration state only; the tables stay as they are."""

import django.core.validators
import django.db.models.deletion
import django.db.models.manager
import tables.validators.finite_number_validator
import tables.validators.mcp_transport_validator
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('rbac', '0020_organizationconfig_retention_timezone'),
        ('tables', '0326_merge_20261217_1145'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # State only: the tables keep their names (Meta.db_table) and their constraints keep
        # the names they had under tables, so no SQL runs.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name='McpTool',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('name', models.CharField(help_text='Unique name for mcp configuration', max_length=255)),
                        ('transport', models.CharField(help_text='http(s) URL of the remote MCP server (SSE). Required.', max_length=2048, validators=[tables.validators.mcp_transport_validator.validate_mcp_transport_url])),
                        ('tool_name', models.CharField(help_text='Name of the MCP tool.', max_length=255)),
                        ('timeout', models.FloatField(default=30, help_text='Request timeout in seconds. Recommended to set.', validators=[tables.validators.finite_number_validator.validate_finite_number, django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(1800)])),
                        ('init_timeout', models.FloatField(default=10, help_text='Timeout for session initialization. Optional, default is 10 seconds.', validators=[tables.validators.finite_number_validator.validate_finite_number, django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(120)])),
                        ('auth_secret', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='mcp_tools', to='tables.secret')),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('labels', models.ManyToManyField(blank=True, related_name='mcp_tools', to='tables.label')),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                    ],
                    options={
                        'verbose_name': 'MCP Tool Data',
                        'verbose_name_plural': 'MCP Tool Data',
                        'db_table': 'tables_mcptool',
                        'abstract': False,
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='McpToolFavorite',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('tool', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='favorited_by', to='tools.mcptool')),
                        ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='favorited_mcp_tools', to=settings.AUTH_USER_MODEL)),
                    ],
                    options={
                        'db_table': 'tables_mcptoolfavorite',
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='PythonCodeTool',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('name', models.TextField()),
                        ('description', models.TextField()),
                        ('variables', models.JSONField(blank=True, default=list)),
                        ('built_in', models.BooleanField(default=False)),
                        ('libraries', models.JSONField(blank=True, default=list, help_text='Libraries a built-in tool\'s code imports, from its requirements.txt, as venv libraries ({"name": ..., "specification": "==<version>"}). A copy of the tool gets a venv with them. Empty for a custom tool.')),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('labels', models.ManyToManyField(blank=True, related_name='python_code_tools', to='tables.label')),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                        ('python_code', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='tables.pythoncode')),
                    ],
                    options={
                        'db_table': 'tables_pythoncodetool',
                        'abstract': False,
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='PythonCodeToolConfig',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('name', models.CharField(max_length=255)),
                        ('configuration', models.JSONField(default=dict)),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                        ('tool', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='tools.pythoncodetool')),
                    ],
                    options={
                        'db_table': 'tables_pythoncodetoolconfig',
                        'abstract': False,
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='PythonCodeToolFavorite',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('tool', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='favorited_by', to='tools.pythoncodetool')),
                        ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='favorited_python_code_tools', to=settings.AUTH_USER_MODEL)),
                    ],
                    options={
                        'db_table': 'tables_pythoncodetoolfavorite',
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.CreateModel(
                    name='ToolFilterPreset',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('name', models.CharField(max_length=150)),
                        ('filter_body', models.JSONField(default=dict)),
                        ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                    ],
                    options={
                        'db_table': 'tables_toolfilterpreset',
                        'abstract': False,
                    },
                ),
                migrations.AddIndex(
                    model_name='mcptool',
                    index=models.Index(fields=['org'], name='tables_mcpt_org_id_eea9ba_idx'),
                ),
                migrations.AddConstraint(
                    model_name='mcptool',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_mcptool_soft_delete_consistency'),
                ),
                migrations.AddConstraint(
                    model_name='mcptool',
                    constraint=models.UniqueConstraint(condition=models.Q(('active', True)), fields=('org', 'name'), name='unique_mcptool_name_per_org'),
                ),
                migrations.AddConstraint(
                    model_name='mcptoolfavorite',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_mcptoolfavorite_soft_delete_consistency'),
                ),
                migrations.AddConstraint(
                    model_name='mcptoolfavorite',
                    constraint=models.UniqueConstraint(fields=('user', 'tool'), name='unique_mcp_tool_favorite'),
                ),
                migrations.AddIndex(
                    model_name='pythoncodetool',
                    index=models.Index(fields=['org'], name='tables_pyth_org_id_947bd6_idx'),
                ),
                migrations.AddConstraint(
                    model_name='pythoncodetool',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_pythoncodetool_soft_delete_consistency'),
                ),
                migrations.AddConstraint(
                    model_name='pythoncodetool',
                    constraint=models.UniqueConstraint(condition=models.Q(('active', True)), fields=('org', 'name'), name='unique_pythoncodetool_name_per_org'),
                ),
                migrations.AddIndex(
                    model_name='pythoncodetoolconfig',
                    index=models.Index(fields=['org'], name='tables_pyth_org_id_955ff9_idx'),
                ),
                migrations.AddConstraint(
                    model_name='pythoncodetoolconfig',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_pythoncodetoolconfig_soft_delete_consistency'),
                ),
                migrations.AlterUniqueTogether(
                    name='pythoncodetoolconfig',
                    unique_together={('org', 'tool', 'name')},
                ),
                migrations.AddConstraint(
                    model_name='pythoncodetoolfavorite',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_pythoncodetoolfavorite_soft_delete_consistency'),
                ),
                migrations.AddConstraint(
                    model_name='pythoncodetoolfavorite',
                    constraint=models.UniqueConstraint(fields=('user', 'tool'), name='unique_python_tool_favorite'),
                ),
                migrations.AddIndex(
                    model_name='toolfilterpreset',
                    index=models.Index(fields=['org'], name='tables_tool_org_id_bbeab9_idx'),
                ),
                migrations.AddConstraint(
                    model_name='toolfilterpreset',
                    constraint=models.UniqueConstraint(fields=('org', 'created_by', 'name'), name='unique_tool_filter_preset_name_per_user'),
                ),
            ],
        ),
    ]
