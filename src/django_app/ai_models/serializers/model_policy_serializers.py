from drf_spectacular.utils import extend_schema_field
from rbac.authorship.user_summary import UserSummarySerializer
from rest_framework import serializers

from ai_models.services.model_access import LIST_FIELD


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
    decision = serializers.IntegerField(read_only=True)


class OrganizationModelPolicyUpdateRequestSerializer(serializers.Serializer):
    """Schema-only; real validation in OrganizationModelPolicyService."""

    enabled_llm_models = _entry_list("Null = every catalog LLM model; [] = none.")
    enabled_embedding_models = _entry_list("Null = every catalog embedding model; [] = none.")
    enabled_decision_models = _entry_list("Null = every catalog System One model; [] = none.")
    custom_models_allowed = serializers.BooleanField(
        required=False, help_text="Whether the organization may use custom models."
    )
    system_one_llm_allowed = serializers.BooleanField(
        required=False, help_text="Whether a System One config may link an LLM config."
    )


class OrganizationModelPolicyResponseSerializer(serializers.Serializer):
    """An organization's model allowlist.

    Serializes an OrganizationModelPolicy, saved or the unsaved default of an organization
    without one. A null list allows every catalog model of its kind; an empty one allows
    none. `updated_at` and `updated_by` are null until the policy is first changed.
    """

    enabled_llm_models = ModelPolicyEntrySerializer(many=True, read_only=True, allow_null=True)
    enabled_embedding_models = ModelPolicyEntrySerializer(
        many=True, read_only=True, allow_null=True
    )
    enabled_decision_models = ModelPolicyEntrySerializer(many=True, read_only=True, allow_null=True)
    custom_models_allowed = serializers.BooleanField(read_only=True)
    system_one_llm_allowed = serializers.BooleanField(read_only=True)
    catalog_counts = serializers.SerializerMethodField()
    updated_at = serializers.DateTimeField(read_only=True, allow_null=True)
    updated_by = UserSummarySerializer(read_only=True, allow_null=True)

    @extend_schema_field(ModelKindCountsSerializer)
    def get_catalog_counts(self, policy) -> dict[str, int]:
        return self.context["catalog_counts"]


class ModelPolicyModelsQuerySerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=[str(kind) for kind in LIST_FIELD])


class ModelPolicyProviderModelsSerializer(serializers.Serializer):
    provider = serializers.CharField(read_only=True)
    label = serializers.CharField(read_only=True)
    models = serializers.ListField(child=serializers.CharField(), read_only=True)
