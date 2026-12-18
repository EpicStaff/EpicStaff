from rest_framework import serializers

from ai_models.domain.specs import ModelKind
from ai_models.services.model_access import SYSTEM_ONE_LLM_OPTION


class CatalogKindQuerySerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=[kind.value for kind in ModelKind])


class CatalogModelsQuerySerializer(CatalogKindQuerySerializer):
    provider = serializers.CharField()
    search = serializers.CharField(required=False, allow_blank=True, default="")


class CatalogSchemasQuerySerializer(CatalogKindQuerySerializer):
    provider = serializers.CharField()
    model = serializers.CharField()


class CatalogFavoriteQuerySerializer(serializers.Serializer):
    provider = serializers.CharField()
    model = serializers.CharField()


class CatalogProviderSerializer(serializers.Serializer):
    """A provider as the picker of one kind offers it.

    The view passes that kind as `kind` and the organization's switch as
    `custom_models_allowed`.
    """

    name = serializers.CharField()
    label = serializers.CharField()
    recommended = serializers.BooleanField()
    custom_models = serializers.SerializerMethodField()
    main_secret_label = serializers.CharField()
    main_secret_help_text = serializers.CharField()
    custom_models_allowed = serializers.SerializerMethodField()
    links_llm_config = serializers.SerializerMethodField()

    def get_custom_models(self, provider) -> bool:
        return provider.takes_custom_models(self.context["kind"])

    def get_custom_models_allowed(self, provider) -> bool:
        """The provider takes custom models and the organization allows them."""
        return self.get_custom_models(provider) and self.context["custom_models_allowed"]

    def get_links_llm_config(self, provider) -> bool:
        """A config of this provider links an LLM config instead of naming a model."""
        return provider is SYSTEM_ONE_LLM_OPTION


class CatalogModelSerializer(serializers.Serializer):
    name = serializers.CharField()
    recommended = serializers.BooleanField()
    deprecation_date = serializers.DateField(allow_null=True)
    limits = serializers.DictField()
    # Catalog models carry no `custom` attribute; DRF falls back to the default for them.
    custom = serializers.BooleanField(read_only=True, default=False)
    is_favorite = serializers.SerializerMethodField()

    def get_is_favorite(self, model) -> bool:
        """The caller starred the model; the view passes the starred names as `favorite_names`."""
        name = model["name"] if isinstance(model, dict) else model.name
        return name in self.context.get("favorite_names", ())
