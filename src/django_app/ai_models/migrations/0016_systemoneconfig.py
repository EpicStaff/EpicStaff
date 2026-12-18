"""Take over SystemOneConfig from tables in migration state only; the table stays as it is."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ai_models', '0015_drop_default_voice_configs'),
        ('rbac', '0020_organizationconfig_retention_timezone'),
        ('tables', '0323_clear_email_of_deleted_users_from_session_principals'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # State only: the table keeps its name (Meta.db_table) and its index and constraints
        # keep the names they had under tables, so no SQL runs.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name='SystemOneConfig',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('custom_name', models.TextField()),
                        ('provider', models.CharField(choices=[('typesafe', 'TypeSafe'), ('openai', 'OpenAI'), ('llm', 'LLM')], max_length=32)),
                        ('model_name', models.CharField(blank=True, max_length=64, null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('api_key_secret', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='system_one_configs', to='tables.secret')),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('llm_config', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='system_one_configs', to='ai_models.llmconfig')),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                    ],
                    options={
                        'db_table': 'tables_systemoneconfig',
                        'abstract': False,
                        'indexes': [models.Index(fields=['org'], name='tables_syst_org_id_55898b_idx')],
                        'constraints': [
                            models.UniqueConstraint(fields=('org', 'custom_name'), name='unique_systemoneconfig_name_per_org'),
                            models.CheckConstraint(condition=models.Q(models.Q(('llm_config__isnull', True), ('provider__in', ['typesafe', 'openai'])), models.Q(('api_key_secret__isnull', True), ('model_name__isnull', True), ('provider', 'llm')), _connector='OR'), name='systemoneconfig_provider_fields'),
                        ],
                    },
                ),
            ],
        ),
    ]
