from ai_models.models import Provider
from ai_models.serializers.model_serializers.embedding_serializers import EmbeddingConfigSerializer
from ai_models.serializers.model_serializers.llm_serializers import LLMConfigSerializer
from rbac.scoping.fields import OrgScopedPrimaryKeyRelatedField
from rest_framework import serializers
from tables.models.secret_models import Secret


class QuickstartSerializer(serializers.Serializer):
    provider = serializers.CharField()
    # Exactly one credential form. `api_key` is the cold start (no secrets exist
    # yet); `api_key_secret_id` reuses one the caller already owns.
    api_key = serializers.CharField(required=False)
    api_key_secret_id = OrgScopedPrimaryKeyRelatedField(
        queryset=Secret.objects.all(), required=False
    )

    def validate_provider(self, value):
        if not Provider.objects.filter(name=value).exists():
            raise serializers.ValidationError(f"Provider '{value}' does not exist.")
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)

        has_api_key = bool(attrs.get("api_key"))
        has_secret = attrs.get("api_key_secret_id") is not None

        if has_api_key and has_secret:
            raise serializers.ValidationError(
                "Provide either api_key or api_key_secret_id, not both."
            )
        if not has_api_key and not has_secret:
            raise serializers.ValidationError("Provide either api_key or api_key_secret_id.")
        return attrs


class QuickstartApplySerializer(serializers.Serializer):
    overwrite = serializers.BooleanField(
        required=False,
        default=False,
        help_text=(
            "Replace default models that are already set. When false, only empty "
            "defaults are filled."
        ),
    )


class QuickstartConfigSerializer(serializers.Serializer):
    config_name = serializers.CharField()
    llm_config = LLMConfigSerializer(allow_null=True)
    embedding_config = EmbeddingConfigSerializer(allow_null=True)


class QuickstartStatusSerializer(serializers.Serializer):
    supported_providers = serializers.ListField(child=serializers.CharField())
    last_config = QuickstartConfigSerializer(allow_null=True)
    is_synced = serializers.BooleanField()
