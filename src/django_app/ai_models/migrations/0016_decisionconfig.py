"""Take over the released tables.SystemOneConfig as ai_models.DecisionConfig, keeping every row.

The model state is created under ai_models; in the database only the table, its org index
and its two constraints are renamed to the new model name.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

RENAME_TO_DECISION_CONFIG = [
    "ALTER TABLE tables_systemoneconfig RENAME TO tables_decisionconfig;",
    "ALTER INDEX tables_syst_org_id_55898b_idx RENAME TO tables_deci_org_id_7f5414_idx;",
    "ALTER TABLE tables_decisionconfig RENAME CONSTRAINT unique_systemoneconfig_name_per_org"
    " TO unique_decisionconfig_name_per_org;",
    "ALTER TABLE tables_decisionconfig RENAME CONSTRAINT systemoneconfig_provider_fields"
    " TO decisionconfig_provider_fields;",
]
RENAME_BACK_TO_SYSTEM_ONE_CONFIG = [
    "ALTER TABLE tables_decisionconfig RENAME CONSTRAINT decisionconfig_provider_fields"
    " TO systemoneconfig_provider_fields;",
    "ALTER TABLE tables_decisionconfig RENAME CONSTRAINT unique_decisionconfig_name_per_org"
    " TO unique_systemoneconfig_name_per_org;",
    "ALTER INDEX tables_deci_org_id_7f5414_idx RENAME TO tables_syst_org_id_55898b_idx;",
    "ALTER TABLE tables_decisionconfig RENAME TO tables_systemoneconfig;",
]


class Migration(migrations.Migration):

    dependencies = [
        ('ai_models', '0015_drop_default_voice_configs'),
        ('rbac', '0020_organizationconfig_retention_timezone'),
        ('tables', '0323_clear_email_of_deleted_users_from_session_principals'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(RENAME_TO_DECISION_CONFIG, RENAME_BACK_TO_SYSTEM_ONE_CONFIG),
            ],
            state_operations=[
                migrations.CreateModel(
                    name='DecisionConfig',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('custom_name', models.TextField()),
                        ('provider', models.CharField(choices=[('typesafe', 'TypeSafe'), ('openai', 'OpenAI'), ('llm', 'LLM')], max_length=32)),
                        ('model_name', models.CharField(blank=True, max_length=64, null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('api_key_secret', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='decision_configs', to='tables.secret')),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('llm_config', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='decision_configs', to='ai_models.llmconfig')),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                    ],
                    options={
                        'db_table': 'tables_decisionconfig',
                        'abstract': False,
                        'indexes': [models.Index(fields=['org'], name='tables_deci_org_id_7f5414_idx')],
                        'constraints': [
                            models.UniqueConstraint(fields=('org', 'custom_name'), name='unique_decisionconfig_name_per_org'),
                            models.CheckConstraint(condition=models.Q(models.Q(('llm_config__isnull', True), ('provider__in', ['typesafe', 'openai'])), models.Q(('api_key_secret__isnull', True), ('model_name__isnull', True), ('provider', 'llm')), _connector='OR'), name='decisionconfig_provider_fields'),
                        ],
                    },
                ),
            ],
        ),
    ]
