"""Take over the voice models from tables in migration state only; the tables stay as they are."""

import django.db.models.deletion
import django.db.models.manager
import django.utils.timezone
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('agents', '0023_agentdefinition_use_default_llm_config'),
        ('rbac', '0018_merge_20261208_1448'),
        ('tables', '0321_remove_deprecated_realtime_models'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # State only: the tables keep their names (Meta.db_table) and their constraints keep
        # the names they had under tables, so no SQL runs.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.CreateModel(
                    name='RealtimeChannel',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('is_enabled', models.BooleanField(default=True)),
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('name', models.CharField(max_length=250)),
                        ('channel_type', models.CharField(choices=[('twilio', 'Twilio')], default='twilio', max_length=50)),
                        ('token', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True, null=True)),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                    ],
                    options={
                        'db_table': 'realtime_channel',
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
                    name='ElevenLabsRealtimeConfig',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('custom_name', models.CharField(max_length=250)),
                        ('model_name', models.CharField(default='eleven_turbo_v2_5', max_length=250)),
                        ('language', models.CharField(blank=True, help_text="ISO-639-1 language code, e.g. 'en'", max_length=10, null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True, null=True)),
                        ('api_key_secret', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='elevenlabs_realtime_configs', to='tables.secret')),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                    ],
                    options={
                        'db_table': 'elevenlabs_realtime_config',
                        'abstract': False,
                    },
                ),
                migrations.CreateModel(
                    name='GeminiRealtimeConfig',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('custom_name', models.CharField(max_length=250)),
                        ('model_name', models.CharField(default='gemini-3.1-flash-live-preview', max_length=250)),
                        ('voice_recognition_prompt', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True, null=True)),
                        ('api_key_secret', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='gemini_realtime_configs', to='tables.secret')),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                    ],
                    options={
                        'db_table': 'gemini_realtime_config',
                        'abstract': False,
                    },
                ),
                migrations.CreateModel(
                    name='OpenAIRealtimeConfig',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('custom_name', models.CharField(max_length=250)),
                        ('model_name', models.CharField(default='gpt-realtime-1.5', max_length=250)),
                        ('base_url', models.TextField(blank=True, null=True)),
                        ('transcription_model_name', models.CharField(blank=True, default='whisper-1', max_length=250, null=True)),
                        ('voice_recognition_prompt', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True, null=True)),
                        ('api_key_secret', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='openai_realtime_configs', to='tables.secret')),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                        ('transcription_api_key_secret', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='openai_realtime_transcription_configs', to='tables.secret')),
                    ],
                    options={
                        'db_table': 'openai_realtime_config',
                        'abstract': False,
                    },
                ),
                migrations.CreateModel(
                    name='RealtimeAgentChat',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('connection_key', models.TextField()),
                        ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                        ('ended_at', models.DateTimeField(blank=True, null=True)),
                        ('duration_seconds', models.FloatField(blank=True, null=True)),
                        ('end_reason', models.CharField(blank=True, choices=[('completed', 'Completed'), ('error', 'Error'), ('cancelled', 'Cancelled'), ('timeout', 'Timeout')], max_length=20, null=True)),
                        ('wake_word', models.CharField(blank=True, max_length=255, null=True)),
                        ('stop_prompt', models.CharField(blank=True, default='stop', max_length=255, null=True)),
                        ('voice', models.CharField(default='alloy', max_length=100)),
                        ('language', models.CharField(blank=True, help_text='ElevenLabs: ISO-639-1 language code', max_length=10, null=True)),
                        ('voice_recognition_prompt', models.TextField(blank=True, help_text='OpenAI / Gemini: transcription hint', null=True)),
                        ('input_audio_format', models.CharField(choices=[('pcm16', 'PCM 16-bit'), ('g711_ulaw', 'G.711 u-law'), ('g711_alaw', 'G.711 a-law')], default='pcm16', max_length=20)),
                        ('output_audio_format', models.CharField(choices=[('pcm16', 'PCM 16-bit'), ('g711_ulaw', 'G.711 u-law'), ('g711_alaw', 'G.711 a-law')], default='pcm16', max_length=20)),
                        ('elevenlabs_config', models.ForeignKey(blank=True, default=None, null=True, on_delete=django.db.models.deletion.SET_NULL, to='realtime.elevenlabsrealtimeconfig')),
                        ('gemini_config', models.ForeignKey(blank=True, default=None, null=True, on_delete=django.db.models.deletion.SET_NULL, to='realtime.geminirealtimeconfig')),
                        ('openai_config', models.ForeignKey(blank=True, default=None, null=True, on_delete=django.db.models.deletion.SET_NULL, to='realtime.openairealtimeconfig')),
                    ],
                    options={
                        'db_table': 'realtime_agent_chat',
                    },
                ),
                migrations.CreateModel(
                    name='ConversationRecording',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('file', models.FileField(upload_to='recordings/%Y/%m/%d/')),
                        ('recording_type', models.CharField(choices=[('inbound', 'Inbound (user audio)'), ('outbound', 'Outbound (agent audio)')], max_length=20)),
                        ('audio_format', models.CharField(default='wav', max_length=10)),
                        ('duration_seconds', models.FloatField(blank=True, null=True)),
                        ('file_size', models.PositiveIntegerField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('rt_agent_chat', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='recordings', to='realtime.realtimeagentchat')),
                    ],
                    options={
                        'db_table': 'conversation_recording',
                    },
                ),
                migrations.CreateModel(
                    name='RealtimeAgentDefinition',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('agent_definition', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, primary_key=True, related_name='realtime_agent', serialize=False, to='agents.agentdefinition')),
                        ('wake_word', models.CharField(blank=True, max_length=255, null=True)),
                        ('stop_prompt', models.CharField(blank=True, default='stop', max_length=255, null=True)),
                        ('language', models.CharField(blank=True, help_text='ISO-639-1 format', max_length=2, null=True)),
                        ('voice_recognition_prompt', models.TextField(blank=True, help_text="The prompt to use for the transcription, to guide the model (e.g. 'Expect words related to technology')", null=True)),
                        ('voice', models.CharField(default='alloy', max_length=100)),
                        ('elevenlabs_config', models.ForeignKey(blank=True, default=None, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='realtime_agent_definitions', to='realtime.elevenlabsrealtimeconfig')),
                        ('gemini_config', models.ForeignKey(blank=True, default=None, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='realtime_agent_definitions', to='realtime.geminirealtimeconfig')),
                        ('openai_config', models.ForeignKey(blank=True, default=None, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='realtime_agent_definitions', to='realtime.openairealtimeconfig')),
                    ],
                    options={
                        'db_table': 'realtime_agent_definition',
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.AddField(
                    model_name='realtimeagentchat',
                    name='rt_agent_definition',
                    field=models.ForeignKey(default=None, null=True, on_delete=django.db.models.deletion.SET_NULL, to='realtime.realtimeagentdefinition'),
                ),
                migrations.CreateModel(
                    name='TwilioChannel',
                    fields=[
                        ('active', models.BooleanField(db_default=True, default=True)),
                        ('soft_deleted_at', models.DateTimeField(blank=True, null=True)),
                        ('soft_delete_batch', models.UUIDField(blank=True, db_index=True, null=True)),
                        ('channel', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, primary_key=True, related_name='twilio', serialize=False, to='realtime.realtimechannel')),
                        ('account_sid', models.CharField(max_length=255)),
                        ('phone_number', models.CharField(blank=True, help_text='E.164 format, e.g. +15551234567', max_length=50, null=True)),
                    ],
                    options={
                        'db_table': 'twilio_channel',
                        'base_manager_name': 'all_objects',
                        'default_manager_name': 'objects',
                    },
                    managers=[
                        ('objects', django.db.models.manager.Manager()),
                        ('all_objects', django.db.models.manager.Manager()),
                    ],
                ),
                migrations.AddField(
                    model_name='realtimechannel',
                    name='realtime_agent_definition',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='channels', to='realtime.realtimeagentdefinition'),
                ),
                migrations.CreateModel(
                    name='RealtimeSessionItem',
                    fields=[
                        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                        ('connection_key', models.TextField()),
                        ('data', models.JSONField()),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                        ('org', models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name='%(app_label)s_%(class)s_set', to='rbac.organization')),
                    ],
                    options={
                        'db_table': 'realtime_session_items',
                        'abstract': False,
                    },
                ),
                migrations.AddIndex(
                    model_name='elevenlabsrealtimeconfig',
                    index=models.Index(fields=['org'], name='elevenlabs__org_id_b9db62_idx'),
                ),
                migrations.AddIndex(
                    model_name='geminirealtimeconfig',
                    index=models.Index(fields=['org'], name='gemini_real_org_id_72f6b1_idx'),
                ),
                migrations.AddIndex(
                    model_name='openairealtimeconfig',
                    index=models.Index(fields=['org'], name='openai_real_org_id_55b18e_idx'),
                ),
                migrations.AddConstraint(
                    model_name='realtimeagentdefinition',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_realtimeagentdefinition_soft_delete_consistency'),
                ),
                migrations.AddField(
                    model_name='twiliochannel',
                    name='auth_token_secret',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='twilio_channels', to='tables.secret'),
                ),
                migrations.AddIndex(
                    model_name='realtimechannel',
                    index=models.Index(fields=['org'], name='realtime_ch_org_id_14c79a_idx'),
                ),
                migrations.AddConstraint(
                    model_name='realtimechannel',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_realtimechannel_soft_delete_consistency'),
                ),
                migrations.AddIndex(
                    model_name='realtimesessionitem',
                    index=models.Index(fields=['org'], name='realtime_se_org_id_d1da6a_idx'),
                ),
                migrations.AddConstraint(
                    model_name='twiliochannel',
                    constraint=models.CheckConstraint(condition=models.Q(models.Q(('active', True), ('soft_deleted_at__isnull', True)), models.Q(('active', False), ('soft_deleted_at__isnull', False)), _connector='OR'), name='tables_twiliochannel_soft_delete_consistency'),
                ),
                migrations.AddConstraint(
                    model_name='twiliochannel',
                    constraint=models.UniqueConstraint(condition=models.Q(('active', True)), fields=('phone_number',), name='unique_live_twilio_phone_number'),
                ),
            ],
        ),
    ]
