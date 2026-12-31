from typing import ClassVar

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from rbac.models.last_edit import LastEditTrackedModel
from rbac.models.org_scoped import OrgScopedModel
from tables.models.base_models import (
    SoftDeleteFields,
    SoftDeleteMixin,
    soft_delete_consistency_constraint,
)


class AudioFormatChoices(models.TextChoices):
    PCM16 = "pcm16", "PCM 16-bit"
    g711_ulaw = "g711_ulaw", "G.711 u-law"
    g711_alaw = "g711_alaw", "G.711 a-law"


# ---------------------------------------------------------------------------
# Provider-specific realtime configuration models
# ---------------------------------------------------------------------------
# Unlike LLMConfig, EmbeddingConfig and DecisionConfig, these models have no DB
# unique constraint on (org, custom_name). Existing installs may already hold
# duplicate names that we chose not to rename, so uniqueness is enforced only by
# the serializer validator. Postgres cannot add a unique constraint that skips
# existing rows, so adding one later needs a data migration that renames the
# duplicates first.


class OpenAIRealtimeConfig(OrgScopedModel, LastEditTrackedModel, SoftDeleteMixin):
    class Meta(OrgScopedModel.Meta):
        abstract = False
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        db_table = "openai_realtime_config"
        constraints = [soft_delete_consistency_constraint()]

    # Rows that use the config keep their link while it's in the recycle bin.
    soft_delete_keeps_references: ClassVar[bool] = True

    custom_name = models.CharField(max_length=250)
    api_key_secret = models.ForeignKey(
        "tables.Secret",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="openai_realtime_configs",
    )
    model_name = models.CharField(max_length=250, default="gpt-realtime-1.5")
    base_url = models.TextField(null=True, blank=True)
    transcription_model_name = models.CharField(
        max_length=250, default="gpt-transcribe", null=True, blank=True
    )
    transcription_api_key_secret = models.ForeignKey(
        "tables.Secret",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="openai_realtime_transcription_configs",
    )
    voice_recognition_prompt = models.TextField(null=True, blank=True)

    # Nullable because configs created before this column existed have no known
    # creation time; they stay NULL rather than getting a guessed one.
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    def __str__(self):
        return self.custom_name


class ElevenLabsRealtimeConfig(OrgScopedModel, LastEditTrackedModel, SoftDeleteMixin):
    class Meta(OrgScopedModel.Meta):
        abstract = False
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        db_table = "elevenlabs_realtime_config"
        constraints = [soft_delete_consistency_constraint()]

    # Rows that use the config keep their link while it's in the recycle bin.
    soft_delete_keeps_references: ClassVar[bool] = True

    custom_name = models.CharField(max_length=250)
    api_key_secret = models.ForeignKey(
        "tables.Secret",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="elevenlabs_realtime_configs",
    )
    model_name = models.CharField(max_length=250, default="eleven_turbo_v2_5")
    language = models.CharField(
        max_length=10,
        null=True,
        blank=True,
        help_text="ISO-639-1 language code, e.g. 'en'",
    )

    # Nullable because configs created before this column existed have no known
    # creation time; they stay NULL rather than getting a guessed one.
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    def __str__(self):
        return self.custom_name


class GeminiRealtimeConfig(OrgScopedModel, LastEditTrackedModel, SoftDeleteMixin):
    class Meta(OrgScopedModel.Meta):
        abstract = False
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        db_table = "gemini_realtime_config"
        constraints = [soft_delete_consistency_constraint()]

    # Rows that use the config keep their link while it's in the recycle bin.
    soft_delete_keeps_references: ClassVar[bool] = True

    custom_name = models.CharField(max_length=250)
    api_key_secret = models.ForeignKey(
        "tables.Secret",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="gemini_realtime_configs",
    )
    model_name = models.CharField(max_length=250, default="gemini-3.1-flash-live-preview")
    voice_recognition_prompt = models.TextField(null=True, blank=True)

    # Nullable because configs created before this column existed have no known
    # creation time; they stay NULL rather than getting a guessed one.
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    def __str__(self):
        return self.custom_name


# ---------------------------------------------------------------------------
# RealtimeAgentDefinition
# ---------------------------------------------------------------------------


class RealtimeAgentDefinition(SoftDeleteFields):
    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        db_table = "realtime_agent_definition"
        constraints = [
            # The model moved from tables; the database constraint keeps its name.
            soft_delete_consistency_constraint(
                name="tables_realtimeagentdefinition_soft_delete_consistency"
            )
        ]

    agent_definition = models.OneToOneField(
        "agents.AgentDefinition",
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="realtime_agent",
    )
    wake_word = models.CharField(max_length=255, null=True, blank=True)
    stop_prompt = models.CharField(max_length=255, null=True, blank=True)
    language = models.CharField(max_length=2, null=True, blank=True, help_text="ISO-639-1 format")
    voice_recognition_prompt = models.TextField(
        null=True,
        blank=True,
        help_text="The prompt to use for the transcription, to guide the model (e.g. 'Expect words related to technology')",
    )
    # Empty means the provider's default voice.
    voice = models.CharField(max_length=100, blank=True, default="")

    # Exactly one of these should be non-null; enforced in clean()
    openai_config = models.ForeignKey(
        "OpenAIRealtimeConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="realtime_agent_definitions",
    )
    elevenlabs_config = models.ForeignKey(
        "ElevenLabsRealtimeConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="realtime_agent_definitions",
    )
    gemini_config = models.ForeignKey(
        "GeminiRealtimeConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="realtime_agent_definitions",
    )

    def clean(self):
        set_count = sum(
            [
                self.openai_config_id is not None,
                self.elevenlabs_config_id is not None,
                self.gemini_config_id is not None,
            ]
        )
        if set_count > 1:
            raise ValidationError(
                "A RealtimeAgentDefinition may have at most one provider config "
                "set (openai_config, elevenlabs_config, or gemini_config)."
            )

    @property
    def active_provider_config(self):
        """Return whichever provider config FK is set, or None."""
        return self.openai_config or self.elevenlabs_config or self.gemini_config

    @property
    def active_provider_config_id(self) -> int | None:
        """Return the id of whichever provider config FK is set, or None."""
        return self.openai_config_id or self.elevenlabs_config_id or self.gemini_config_id

    @property
    def provider_name(self) -> str | None:
        """Return 'openai', 'elevenlabs', 'gemini', or None."""
        if self.openai_config_id is not None:
            return "openai"
        if self.elevenlabs_config_id is not None:
            return "elevenlabs"
        if self.gemini_config_id is not None:
            return "gemini"
        return None


# ---------------------------------------------------------------------------
# RealtimeAgentChat  (session snapshot)
# ---------------------------------------------------------------------------


class RealtimeAgentChat(models.Model):
    class EndReason(models.TextChoices):
        COMPLETED = "completed", "Completed"
        ERROR = "error", "Error"
        CANCELLED = "cancelled", "Cancelled"
        TIMEOUT = "timeout", "Timeout"

    class Meta:
        db_table = "realtime_agent_chat"

    rt_agent_definition = models.ForeignKey(
        "RealtimeAgentDefinition",
        on_delete=models.SET_NULL,
        null=True,
        default=None,
    )
    connection_key = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    duration_seconds = models.FloatField(null=True, blank=True)
    end_reason = models.CharField(
        max_length=20,
        choices=EndReason.choices,
        null=True,
        blank=True,
    )

    # Generic snapshot fields (always filled)
    wake_word = models.CharField(max_length=255, null=True, blank=True)
    stop_prompt = models.CharField(max_length=255, null=True, blank=True)
    # Empty means the provider's default voice.
    voice = models.CharField(max_length=100, blank=True, default="")

    # Provider-specific snapshot text fields (null when not applicable)
    language = models.CharField(
        max_length=10,
        null=True,
        blank=True,
        help_text="ElevenLabs: ISO-639-1 language code",
    )
    voice_recognition_prompt = models.TextField(
        null=True, blank=True, help_text="OpenAI / Gemini: transcription hint"
    )
    input_audio_format = models.CharField(
        max_length=20,
        choices=AudioFormatChoices.choices,
        default=AudioFormatChoices.PCM16,
    )
    output_audio_format = models.CharField(
        max_length=20,
        choices=AudioFormatChoices.choices,
        default=AudioFormatChoices.PCM16,
    )

    # Config FK snapshot (only one non-null per session)
    openai_config = models.ForeignKey(
        "OpenAIRealtimeConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
    )
    elevenlabs_config = models.ForeignKey(
        "ElevenLabsRealtimeConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
    )
    gemini_config = models.ForeignKey(
        "GeminiRealtimeConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
    )


# ---------------------------------------------------------------------------
# ConversationRecording
# ---------------------------------------------------------------------------


class ConversationRecording(models.Model):
    class RecordingType(models.TextChoices):
        INBOUND = "inbound", "Inbound (user audio)"
        OUTBOUND = "outbound", "Outbound (agent audio)"

    class Meta:
        db_table = "conversation_recording"

    rt_agent_chat = models.ForeignKey(
        "RealtimeAgentChat",
        on_delete=models.CASCADE,
        related_name="recordings",
    )
    file = models.FileField(upload_to="recordings/%Y/%m/%d/")
    recording_type = models.CharField(max_length=20, choices=RecordingType.choices)
    audio_format = models.CharField(max_length=10, default="wav")
    duration_seconds = models.FloatField(null=True, blank=True)
    file_size = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.rt_agent_chat_id}/{self.recording_type}"


# ---------------------------------------------------------------------------
# RealtimeSessionItem
# ---------------------------------------------------------------------------


class RealtimeSessionItem(OrgScopedModel, models.Model):
    class Meta(OrgScopedModel.Meta):
        abstract = False
        db_table = "realtime_session_items"

    connection_key = models.TextField()
    data = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
