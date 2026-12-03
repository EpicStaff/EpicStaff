from drf_spectacular.utils import extend_schema_field
from rbac.authorship.user_summary import UserSummarySerializer
from rest_framework import serializers

from ai_models.domain.specs import ModelKind
from ai_models.services.model_policy_service import ENABLED_TIER, GRANTED_TIER


class ModelPolicyEntrySerializer(serializers.Serializer):
    provider = serializers.CharField(
        help_text="The catalog provider name; an alias is accepted and stored as the catalog name."
    )
    model = serializers.CharField(help_text="The catalog model name.")


def _entry_list(help_text: str):
    return ModelPolicyEntrySerializer(
        many=True, required=False, allow_null=True, help_text=help_text
    )


class ModelKindCountsSerializer(serializers.Serializer):
    llm = serializers.IntegerField(read_only=True)
    embedding = serializers.IntegerField(read_only=True)


class OrganizationModelPolicyUpdateRequestSerializer(serializers.Serializer):
    """Schema-only; real validation in OrganizationModelPolicyService."""

    granted_llm_models = _entry_list("Superadmin only. Null = every catalog LLM model.")
    granted_embedding_models = _entry_list("Superadmin only. Null = every catalog embedding model.")
    enabled_llm_models = _entry_list(
        "Null = every granted LLM model. Must be within the granted list."
    )
    enabled_embedding_models = _entry_list(
        "Null = every granted embedding model. Must be within the granted list."
    )
    custom_models_allowed = serializers.BooleanField(required=False, help_text="Superadmin only.")


class OrganizationModelPolicyResponseSerializer(serializers.Serializer):
    """An organization's model allowlist.

    Serializes an OrganizationModelPolicy, saved or the unsaved default of an organization
    without one. A null list is unrestricted; an empty one allows no catalog model of its
    kind. `updated_at` and `updated_by` are null until the policy is first changed.
    """

    granted_llm_models = ModelPolicyEntrySerializer(many=True, read_only=True, allow_null=True)
    granted_embedding_models = ModelPolicyEntrySerializer(
        many=True, read_only=True, allow_null=True
    )
    enabled_llm_models = ModelPolicyEntrySerializer(many=True, read_only=True, allow_null=True)
    enabled_embedding_models = ModelPolicyEntrySerializer(
        many=True, read_only=True, allow_null=True
    )
    custom_models_allowed = serializers.BooleanField(read_only=True)
    catalog_counts = serializers.SerializerMethodField()
    updated_at = serializers.DateTimeField(read_only=True, allow_null=True)
    updated_by = UserSummarySerializer(read_only=True, allow_null=True)

    @extend_schema_field(ModelKindCountsSerializer)
    def get_catalog_counts(self, policy) -> dict[str, int]:
        return self.context["catalog_counts"]


class OrganizationModelPolicyUpdateResponseSerializer(OrganizationModelPolicyResponseSerializer):
    pruned = serializers.SerializerMethodField(
        help_text="Enabled entries dropped per kind because this change shrank the granted list."
    )

    @extend_schema_field(ModelKindCountsSerializer)
    def get_pruned(self, policy) -> dict[str, int]:
        return self.context["pruned"]


class ModelPolicyModelsQuerySerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=[str(ModelKind.LLM), str(ModelKind.EMBEDDING)])
    tier = serializers.ChoiceField(choices=[GRANTED_TIER, ENABLED_TIER])


class ModelPolicyProviderModelsSerializer(serializers.Serializer):
    provider = serializers.CharField(read_only=True)
    label = serializers.CharField(read_only=True)
    models = serializers.ListField(child=serializers.CharField(), read_only=True)
