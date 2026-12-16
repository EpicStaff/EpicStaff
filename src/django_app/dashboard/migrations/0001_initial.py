import django.contrib.postgres.fields
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('rbac', '0016_alter_rolepermission_resource_type'),
    ]

    operations = [
        migrations.CreateModel(
            name='DashboardReport',
            fields=[
                ('org', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, primary_key=True, related_name='dashboard_report', serialize=False, to='rbac.organization')),
                ('built_at', models.DateTimeField()),
                ('rolled_up_through', models.DateField(blank=True, null=True)),
                ('agents', models.PositiveIntegerField(default=0)),
                ('flows', models.PositiveIntegerField(default=0)),
                ('roles_builtin', models.PositiveIntegerField(default=0)),
                ('roles_custom', models.PositiveIntegerField(default=0)),
                ('users', models.PositiveIntegerField(default=0)),
                ('knowledge_total', models.PositiveIntegerField(default=0)),
                ('knowledge_naive', models.PositiveIntegerField(default=0)),
                ('knowledge_graph', models.PositiveIntegerField(default=0)),
                ('knowledge_not_indexed', models.PositiveIntegerField(default=0)),
                ('files', models.PositiveIntegerField(default=0)),
                ('files_bytes', models.PositiveBigIntegerField(default=0)),
                ('llm_configs', models.PositiveIntegerField(default=0)),
                ('embedding_configs', models.PositiveIntegerField(default=0)),
                ('realtime_configs', models.PositiveIntegerField(default=0)),
                ('tools_python', models.PositiveIntegerField(default=0)),
                ('tools_mcp', models.PositiveIntegerField(default=0)),
                ('plugins', models.PositiveIntegerField(default=0)),
            ],
        ),
        migrations.CreateModel(
            name='DashboardActiveTrigger',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('trigger_type', models.CharField(choices=[('schedule', 'Schedule'), ('webhook', 'Webhook'), ('telegram', 'Telegram')], max_length=16)),
                ('node_id', models.BigIntegerField()),
                ('node_name', models.CharField(max_length=255)),
                ('graph_id', models.BigIntegerField()),
                ('graph_name', models.CharField(max_length=255)),
                ('next_run_at', models.DateTimeField(blank=True, null=True)),
                ('last_event_at', models.DateTimeField(blank=True, null=True)),
                ('org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='dashboard_active_triggers', to='rbac.organization')),
            ],
        ),
        migrations.CreateModel(
            name='DashboardKnowledgeUsage',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('rag_type', models.CharField(choices=[('naive', 'Naive RAG'), ('graph', 'GraphRAG')], max_length=16)),
                ('collections', models.PositiveIntegerField(default=0)),
                ('embedding_tokens', models.PositiveBigIntegerField(default=0)),
                ('llm_input_tokens', models.PositiveBigIntegerField(default=0)),
                ('llm_output_tokens', models.PositiveBigIntegerField(default=0)),
                ('cost_usd', models.DecimalField(decimal_places=6, default=0, max_digits=18)),
                ('unknown_cost_count', models.PositiveIntegerField(default=0)),
                ('org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='dashboard_knowledge_usage', to='rbac.organization')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('org', 'rag_type'), name='unique_dashboard_knowledge_usage_per_rag_type')],
            },
        ),
        migrations.CreateModel(
            name='DashboardSessionDailyStat',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('day', models.DateField()),
                ('graph_id', models.BigIntegerField()),
                ('graph_name', models.CharField(max_length=255)),
                ('status', models.CharField(max_length=32)),
                ('trigger_type', models.CharField(max_length=32)),
                ('source_kind', models.CharField(max_length=32)),
                ('source_ref', models.CharField(blank=True, default='', max_length=64)),
                ('source_name', models.CharField(blank=True, default='', max_length=256)),
                ('is_test', models.BooleanField(default=False)),
                ('session_count', models.PositiveIntegerField(default=0)),
                ('duration_seconds_sum', models.PositiveBigIntegerField(default=0)),
                ('duration_histogram', django.contrib.postgres.fields.ArrayField(base_field=models.PositiveIntegerField(), size=15)),
                ('prompt_tokens', models.PositiveBigIntegerField(default=0)),
                ('completion_tokens', models.PositiveBigIntegerField(default=0)),
                ('cached_prompt_tokens', models.PositiveBigIntegerField(default=0)),
                ('total_tokens', models.PositiveBigIntegerField(default=0)),
                ('successful_requests', models.PositiveBigIntegerField(default=0)),
                ('cost_usd', models.DecimalField(decimal_places=6, default=0, max_digits=18)),
                ('unknown_cost_count', models.PositiveIntegerField(default=0)),
                ('org', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='dashboard_session_daily_stats', to='rbac.organization')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('org', 'day', 'graph_id', 'status', 'trigger_type', 'source_kind', 'source_ref', 'is_test'), name='unique_dashboard_session_daily_stat')],
            },
        ),
    ]
