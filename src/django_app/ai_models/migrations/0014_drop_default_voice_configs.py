from django.db import migrations


class Migration(migrations.Migration):
    """Drop the default voice and transcription configs.

    They point at the deprecated `tables.RealtimeConfig` and
    `tables.RealtimeTranscriptionConfig`, which `tables` deletes right after this.
    """

    dependencies = [
        ("ai_models", "0013_merge_20261208_1705"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="defaultmodels",
            name="voice_llm_config",
        ),
        migrations.RemoveField(
            model_name="defaultmodels",
            name="transcription_llm_config",
        ),
    ]
