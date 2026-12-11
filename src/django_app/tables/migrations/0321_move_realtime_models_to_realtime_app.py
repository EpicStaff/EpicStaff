"""Drop the voice models from tables state; the realtime app owns the same tables now."""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('realtime', '0001_initial'),
        ('storage_credentials', '0003_realtime_agent_chat_to_realtime_app'),
        ('tables', '0320_remove_deprecated_realtime_models'),
    ]

    operations = [
        # State only: realtime owns the same tables now, so neither the tables nor their
        # constraints may be dropped or altered.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField(
                    model_name='elevenlabsrealtimeconfig',
                    name='api_key_secret',
                ),
                migrations.RemoveField(
                    model_name='elevenlabsrealtimeconfig',
                    name='created_by',
                ),
                migrations.RemoveField(
                    model_name='elevenlabsrealtimeconfig',
                    name='org',
                ),
                migrations.RemoveField(
                    model_name='realtimeagentchat',
                    name='elevenlabs_config',
                ),
                migrations.RemoveField(
                    model_name='realtimeagentdefinition',
                    name='elevenlabs_config',
                ),
                migrations.RemoveField(
                    model_name='geminirealtimeconfig',
                    name='api_key_secret',
                ),
                migrations.RemoveField(
                    model_name='geminirealtimeconfig',
                    name='created_by',
                ),
                migrations.RemoveField(
                    model_name='geminirealtimeconfig',
                    name='org',
                ),
                migrations.RemoveField(
                    model_name='realtimeagentchat',
                    name='gemini_config',
                ),
                migrations.RemoveField(
                    model_name='realtimeagentdefinition',
                    name='gemini_config',
                ),
                migrations.RemoveField(
                    model_name='openairealtimeconfig',
                    name='api_key_secret',
                ),
                migrations.RemoveField(
                    model_name='openairealtimeconfig',
                    name='created_by',
                ),
                migrations.RemoveField(
                    model_name='openairealtimeconfig',
                    name='org',
                ),
                migrations.RemoveField(
                    model_name='openairealtimeconfig',
                    name='transcription_api_key_secret',
                ),
                migrations.RemoveField(
                    model_name='realtimeagentchat',
                    name='openai_config',
                ),
                migrations.RemoveField(
                    model_name='realtimeagentdefinition',
                    name='openai_config',
                ),
                migrations.RemoveField(
                    model_name='realtimeagentchat',
                    name='rt_agent_definition',
                ),
                migrations.RemoveField(
                    model_name='realtimeagentdefinition',
                    name='agent_definition',
                ),
                migrations.RemoveField(
                    model_name='realtimechannel',
                    name='realtime_agent_definition',
                ),
                migrations.RemoveField(
                    model_name='realtimechannel',
                    name='created_by',
                ),
                migrations.RemoveField(
                    model_name='realtimechannel',
                    name='org',
                ),
                migrations.RemoveField(
                    model_name='twiliochannel',
                    name='channel',
                ),
                migrations.RemoveField(
                    model_name='realtimesessionitem',
                    name='created_by',
                ),
                migrations.RemoveField(
                    model_name='realtimesessionitem',
                    name='org',
                ),
                migrations.RemoveField(
                    model_name='twiliochannel',
                    name='auth_token_secret',
                ),
                migrations.DeleteModel(
                    name='ConversationRecording',
                ),
                migrations.DeleteModel(
                    name='ElevenLabsRealtimeConfig',
                ),
                migrations.DeleteModel(
                    name='GeminiRealtimeConfig',
                ),
                migrations.DeleteModel(
                    name='OpenAIRealtimeConfig',
                ),
                migrations.DeleteModel(
                    name='RealtimeAgentChat',
                ),
                migrations.DeleteModel(
                    name='RealtimeAgentDefinition',
                ),
                migrations.DeleteModel(
                    name='RealtimeChannel',
                ),
                migrations.DeleteModel(
                    name='RealtimeSessionItem',
                ),
                migrations.DeleteModel(
                    name='TwilioChannel',
                ),
            ],
        ),
    ]
