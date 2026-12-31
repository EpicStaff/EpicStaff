from copy import copy

from rbac.authorship import (
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
)
from rbac.scoping.fields import (
    OrgScopedPrimaryKeyRelatedField,
    OrgScopedUniqueValidator,
    resolve_active_org_id,
)
from rest_framework import serializers
from src.shared.decision_models.base import LLM_PROVIDER
from tables.exceptions import ConfigValidationError
from tables.models.secret_models import Secret
from tables.serializers.utils.reference_names import ReferenceNamesSerializerMixin
from tables.serializers.utils.soft_delete_fields import KeptLinkPrimaryKeyRelatedField
from tables.services.secrets.request_actor import actor_from_request

from ai_models.domain.specs import ModelKind
from ai_models.models import DecisionConfig, LLMConfig
from ai_models.repository import CatalogRepository
from ai_models.services.config_validation import ConfigValidationService
from ai_models.services.decision_config_review import DecisionConfigReviewService

_LLM_OPTION_FIELD_UNUSED = "The LLM option does not use this field."


def decision_config_value_errors(config: DecisionConfig) -> dict[str, list[str]]:
    """Return the errors of values `config` may never hold, by API field name.

    A provider or model the catalog does not have, and a field only the other option (a
    catalog provider or the LLM option) uses. A missing value is not an error here: an
    imported config may have no model or linked LLM config.
    """
    if config.provider == LLM_PROVIDER:
        unused_by_field = {
            "model_name": config.model_name is not None,
            "api_key_secret_id": config.api_key_secret_id is not None,
            "connection": config.connection != {},
        }
        return {
            field: [_LLM_OPTION_FIELD_UNUSED] for field, sent in unused_by_field.items() if sent
        }
    if DecisionConfigReviewService().provider(config.provider) is None:
        return {"provider": ["Not a decision model provider."]}
    errors = {}
    if config.model_name is not None and (
        CatalogRepository.default().model(ModelKind.DECISION, config.provider, config.model_name)
        is None
    ):
        errors["model_name"] = ["Not in the model catalog."]
    if config.llm_config_id is not None:
        errors["llm_config"] = ["This provider does not use an LLM configuration."]
    return errors


class DecisionConfigSerializer(
    ReferenceNamesSerializerMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    serializers.ModelSerializer,
):
    """Check a decision model config against the model catalog and the organization's limit on write.

    The limit is checked on every write, also on a rename. Everything else is checked on
    create and when the write changes a checked value, on the whole resulting config, so
    one that only needs review can still be renamed. Provider and model are compared,
    stored and read under their catalog names: an alias or a bare model name saved before
    the catalog is the same model, not a change.

    Must be built with the request in its context.
    """

    reference_name_fields = {"api_key_secret_id": "secret"}

    # Both without a maximum length: a name the catalog does not have is refused as such.
    provider = serializers.CharField(allow_blank=True)
    model_name = serializers.CharField(required=False, allow_null=True)
    api_key_secret_id = KeptLinkPrimaryKeyRelatedField(
        queryset=Secret.all_objects.all(),
        source="api_key_secret",
        required=False,
        allow_null=True,
    )
    llm_config = OrgScopedPrimaryKeyRelatedField(
        queryset=LLMConfig.objects.all(), required=False, allow_null=True
    )
    custom_name = serializers.CharField(
        validators=[
            OrgScopedUniqueValidator(
                queryset=DecisionConfig.objects.all(),
                message="A decision model config with this name already exists.",
            )
        ]
    )
    needs_review = serializers.SerializerMethodField()
    review_reasons = serializers.SerializerMethodField()
    model_allowed = serializers.SerializerMethodField()

    class Meta:
        model = DecisionConfig
        fields = [
            "id",
            "custom_name",
            "provider",
            "model_name",
            "api_key_secret_id",
            "llm_config",
            "connection",
            "needs_review",
            "review_reasons",
            "model_allowed",
            "org",
            "created_by",
            "created_at",
        ]
        read_only_fields = ["org", "created_by", "created_at"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        config = self._resulting_config(attrs)
        for name in ("provider", "model_name"):
            if name in attrs:
                attrs[name] = getattr(config, name)

        errors = {}
        if self.instance is None or self._checked_values(config) != self._checked_values(
            self.instance
        ):
            errors = self._catalog_errors(config)
        block_reason = self._review().block_reason(config)
        if block_reason is not None:
            field = "provider" if config.provider == LLM_PROVIDER else "model_name"
            errors.setdefault(field, [block_reason])
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def to_representation(self, config):
        data = super().to_representation(config)
        data["provider"], data["model_name"] = self._review().catalog_names(
            config.provider, config.model_name
        )
        return data

    def get_needs_review(self, config) -> bool:
        return bool(self.get_review_reasons(config))

    def get_review_reasons(self, config) -> list[str]:
        # Both review fields read this, so the reasons are kept per config.
        reasons_by_config = self.__dict__.setdefault("_review_reasons_by_config", {})
        if config.pk not in reasons_by_config:
            reasons_by_config[config.pk] = self._review().review_reasons(config)
        return reasons_by_config[config.pk]

    def get_model_allowed(self, config) -> bool:
        return self._review().block_reason(config) is None

    def _review(self) -> DecisionConfigReviewService:
        # One service per serializer: a list response renders every config with one
        # serializer, so it reads the organization's limit once.
        return self.__dict__.setdefault("_review_service", DecisionConfigReviewService())

    def _resulting_config(self, attrs: dict) -> DecisionConfig:
        """Return an unsaved copy of the config as this write would leave it, under catalog names."""
        if self.instance is None:
            config = DecisionConfig(org_id=resolve_active_org_id(self.context["request"]))
        else:
            config = copy(self.instance)
        for name, value in attrs.items():
            setattr(config, name, value)
        config.provider, config.model_name = self._review().catalog_names(
            config.provider, config.model_name
        )
        return config

    def _checked_values(self, config: DecisionConfig) -> tuple:
        return (
            *self._review().catalog_names(config.provider, config.model_name),
            config.api_key_secret_id,
            config.llm_config_id,
            config.connection,
        )

    def _catalog_errors(self, config: DecisionConfig) -> dict:
        errors = decision_config_value_errors(config)
        if config.provider == LLM_PROVIDER:
            if config.llm_config_id is None:
                errors["llm_config"] = ["Pick an LLM configuration."]
            return errors
        provider = self._review().provider(config.provider)
        # Without a known provider, nothing says what the other fields must hold.
        if provider is None:
            return errors
        if config.model_name is None:
            errors["model_name"] = ["Pick a model."]
        # A missing key is accepted: DecisionConfigReviewService flags it and refuses the run.
        connection_errors = self._connection_errors(config)
        if connection_errors:
            errors["connection"] = connection_errors
        return errors

    def _connection_errors(self, config: DecisionConfig) -> dict[str, list[str]] | list[str]:
        """Return the first error of each connection field; a list when `connection` is no object."""
        keeps_provider = (
            self.instance is not None and self._checked_values(self.instance)[0] == config.provider
        )
        try:
            ConfigValidationService().validate(
                ModelKind.DECISION,
                config.provider,
                config.model_name or "",
                {},
                config.connection,
                config.org_id,
                stored_connection=self.instance.connection if keeps_provider else None,
                actor=actor_from_request(self.context.get("request")),
            )
        except ConfigValidationError as error:
            connection_errors = error.detail["connection"]
            if isinstance(connection_errors, dict):
                return {name: messages[:1] for name, messages in connection_errors.items()}
            return connection_errors
        return {}
