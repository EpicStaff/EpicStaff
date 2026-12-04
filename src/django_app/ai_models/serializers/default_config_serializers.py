from rbac.scoping.fields import OrgScopedPrimaryKeyRelatedField
from rest_framework import serializers
from tables.models import RealtimeConfig, RealtimeTranscriptionConfig

from ai_models.models import DefaultModels, EmbeddingConfig, LLMConfig


class DefaultModelsSerializer(serializers.ModelSerializer):
    agent_llm_config = OrgScopedPrimaryKeyRelatedField(
        queryset=LLMConfig.objects.all(), required=False, allow_null=True
    )
    agent_fcm_llm_config = OrgScopedPrimaryKeyRelatedField(
        queryset=LLMConfig.objects.all(), required=False, allow_null=True
    )
    flow_assistant_llm_config = OrgScopedPrimaryKeyRelatedField(
        queryset=LLMConfig.objects.all(), required=False, allow_null=True
    )
    cdt_llm_config = OrgScopedPrimaryKeyRelatedField(
        queryset=LLMConfig.objects.all(), required=False, allow_null=True
    )
    embedding_config = OrgScopedPrimaryKeyRelatedField(
        queryset=EmbeddingConfig.objects.all(), required=False, allow_null=True
    )
    voice_llm_config = OrgScopedPrimaryKeyRelatedField(
        queryset=RealtimeConfig.objects.all(), required=False, allow_null=True
    )
    transcription_llm_config = OrgScopedPrimaryKeyRelatedField(
        queryset=RealtimeTranscriptionConfig.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = DefaultModels
        exclude = ["org", "created_by"]
