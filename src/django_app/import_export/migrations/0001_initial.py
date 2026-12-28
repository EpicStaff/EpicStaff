"""Take over TransferJob from tables in migration state only; the table stays as it is."""

import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        # The table exists from here; this migration only takes it over in state.
        ('tables', '0337_move_knowledge_models_to_knowledge_app'),
        ('rbac', '0020_organizationconfig_retention_timezone'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # State only: the table keeps its name (Meta.db_table) and its indexes keep the
        # names they had under tables, so no SQL runs.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name='TransferJob',
                    fields=[
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                        ('kind', models.CharField(choices=[('export', 'Export'), ('import', 'Import')], max_length=10)),
                        ('main_entity', models.CharField(choices=[('Flow', 'Flow'), ('SourceCollection', 'Source Collection'), ('PythonCodeTool', 'Python Code Tool'), ('MCPTool', 'Mcp Tool'), ('AuditFilterPreset', 'Audit Filter Preset'), ('Session', 'Session'), ('ClassificationDecisionTableNode', 'Classification Decision Table Node'), ('AgentDefinition', 'Agent Definition'), ('Venv', 'Venv'), ('CustomLibrary', 'Custom Library'), ('FlowNodes', 'Flow Nodes'), ('Tools', 'Tools')], max_length=40)),
                        ('status', models.CharField(choices=[('queued', 'Queued'), ('running', 'Running'), ('completed', 'Completed'), ('failed', 'Failed')], default='queued', max_length=10)),
                        ('display_name', models.CharField(blank=True, default='', max_length=255)),
                        ('request', models.JSONField(blank=True, default=dict)),
                        ('archive_key', models.CharField(blank=True, default='', max_length=512)),
                        ('file_name', models.CharField(blank=True, default='', max_length=255)),
                        ('result', models.JSONField(blank=True, null=True)),
                        ('error', models.JSONField(blank=True, null=True)),
                        ('started_at', models.DateTimeField(blank=True, null=True)),
                        ('finished_at', models.DateTimeField(blank=True, null=True)),
                        ('expires_at', models.DateTimeField()),
                        ('api_key', models.ForeignKey(default=None, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='rbac.apikey')),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                    ],
                    options={
                        'db_table': 'tables_transferjob',
                        'abstract': False,
                        'indexes': [models.Index(fields=['org', 'created_by', '-created_at'], name='tables_tran_org_id_d17f5d_idx'), models.Index(fields=['expires_at'], name='tables_tran_expires_7969bd_idx'), models.Index(fields=['status', 'started_at'], name='tables_tran_status_44b943_idx')],
                    },
                ),
            ],
            database_operations=[],
        ),
    ]
