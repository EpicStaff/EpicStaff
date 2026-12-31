import math

from rest_framework import serializers
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin
from tables.validators.extra_headers_validator import validate_extra_headers
from tables.validators.token_price_validator import (
    validate_cache_prices_need_base_prices,
    validate_token_prices_set_together,
)

from ai_models.models import (
    DecisionConfig,
    EmbeddingConfig,
    EmbeddingModel,
    LLMConfig,
    LLMModel,
)
from ai_models.models.llm_models import (
    LLM_CONFIG_TIMEOUT_MAX_SECONDS,
    LLM_CONFIG_TIMEOUT_MIN_SECONDS,
)
from ai_models.serializers.model_serializers.decision_config_serializers import (
    decision_config_value_errors,
)


class BaseConfigImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    model_class = None
    provider_field = None
    config_model = None
    model_fk_field = None

    class Meta:
        abstract = True
        model = None
        exclude = ["created_by", "api_key_secret"]

    def get_fields(self):
        fields = super().get_fields()
        if self.model_class and self.model_fk_field:
            fields["model_id"] = serializers.PrimaryKeyRelatedField(
                queryset=self.model_class.objects.all(),
                source=self.model_fk_field,
                write_only=True,
                allow_null=True,
            )
        return fields


class LLMConfigTimeoutImportField(serializers.FloatField):
    """Clamp a timeout onto the model's bounds instead of rejecting it.

    Exports from before the timeout was bounded can carry any value, NaN and Infinity
    included, and one rejected config would roll back the whole import.
    """

    def to_internal_value(self, data):
        timeout = super().to_internal_value(data)
        if math.isnan(timeout):
            return LLMConfig._meta.get_field("timeout").get_default()
        return min(max(timeout, LLM_CONFIG_TIMEOUT_MIN_SECONDS), LLM_CONFIG_TIMEOUT_MAX_SECONDS)


class LLMConfigImportSerializer(BaseConfigImportSerializer):
    model_class = LLMModel
    provider_field = "llm_provider"
    model_fk_field = "model"
    config_model = LLMConfig

    model = serializers.PrimaryKeyRelatedField(read_only=True)
    timeout = LLMConfigTimeoutImportField(allow_null=True, required=False)

    class Meta(BaseConfigImportSerializer.Meta):
        model = LLMConfig
        # Keep created_at out of the export: it is the source system's creation time,
        # which the config an import creates never has.
        exclude = [*BaseConfigImportSerializer.Meta.exclude, "created_at"]
        extra_kwargs = {"extra_headers": {"validators": [validate_extra_headers]}}

    def validate(self, attrs):
        attrs = super().validate(attrs)
        validate_token_prices_set_together(
            attrs.get("input_cost_per_token"), attrs.get("output_cost_per_token")
        )
        validate_cache_prices_need_base_prices(
            attrs.get("input_cost_per_token"),
            attrs.get("output_cost_per_token"),
            attrs.get("cache_read_cost_per_token"),
            attrs.get("cache_write_cost_per_token"),
        )
        return attrs


class EmbeddingConfigImportSerializer(BaseConfigImportSerializer):
    model_class = EmbeddingModel
    provider_field = "embedding_provider"
    model_fk_field = "model"
    config_model = EmbeddingConfig

    embedding_model = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta(BaseConfigImportSerializer.Meta):
        model = EmbeddingConfig
        # Keep created_at out of the export: it is the source system's creation time,
        # which the config an import creates never has.
        exclude = [*BaseConfigImportSerializer.Meta.exclude, "created_at"]
        extra_kwargs = {"extra_headers": {"validators": [validate_extra_headers]}}


class DecisionConfigImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    """A config's own fields. The strategy adds the name of its key's secret
    (`LinkedSecretsStrategy`); the secret's id and value never travel."""

    model_name = serializers.CharField(max_length=255, required=False, allow_null=True)

    class Meta:
        model = DecisionConfig
        exclude = ["created_by", "created_at", "api_key_secret"]

    def validate(self, attrs):
        # The database forbids the other option's fields, and DRF does not run
        # check constraints: reject them here so a crafted file is a 400, not a 500.
        # Required fields are not checked: the strategy may have cleared the model or the
        # LLM link. Neither is an empty provider: it was cleared with every value it governs.
        config = DecisionConfig(**attrs)
        errors = decision_config_value_errors(config) if config.provider else {}
        if errors:
            raise serializers.ValidationError(errors)
        return attrs
