from django.db.models import Q
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.strategies.base import EntityImportExportStrategy
from import_export.utils import create_filters, resolve_import_organization
from rbac.authorship import resolve_author
from rbac.models.enums import ResourceType
from utils.naming import ensure_unique_identifier

from ai_models.import_export.serializers.llm_models import (
    EmbeddingModelImportSerializer,
    LLMModelImportSerializer,
)
from ai_models.models import EmbeddingModel, LLMModel, Provider


class BaseProviderModelStrategy(EntityImportExportStrategy):
    resource_type = ResourceType.LLM_CONFIGS
    model_class = None
    serializer_class = None
    tag_entity = None
    provider_field = "provider"
    # The columns a reuse lookup compares, next to the provider name: every column the
    # export carries besides the id, tags and provider. `org` is the source
    # organization's id: a custom model is reused only where that id equals the
    # importing organization's, so an import into another organization creates a copy.
    compared_fields: tuple[str, ...]

    def get_instance(self, entity_id: int):
        return self.model_class.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance) -> dict:
        return {
            "id": instance.id,
            "name": f"{getattr(instance, self.provider_field).name}/{instance.name}",
        }

    def extract_dependencies_from_instance(self, instance):
        deps = {}
        if getattr(instance, "tags", None):
            deps[self.tag_entity] = set(instance.tags.values_list("id", flat=True))
        return deps

    def get_org_scope_q(self, org_id: int) -> Q:
        if org_id is None:
            return Q()
        return Q(is_custom=False) | Q(org_id=org_id)

    def create_entity(self, data, id_mapper: IDMapper, **kwargs):
        organization = resolve_import_organization(kwargs.get("org_id"))
        if "name" in data:
            existing_names = self.model_class.objects.filter(org=organization).values_list(
                "name", flat=True
            )
            data["name"] = ensure_unique_identifier(
                base_name=data["name"],
                existing_names=existing_names,
                max_length=self.model_class._meta.get_field("name").max_length,
            )

        tags_ids = self._get_tags(data, id_mapper)
        provider_name = data.pop("provider_name")
        provider = Provider.objects.get(name=provider_name)
        serializer = self.serializer_class(
            data={
                **data,
                "provider_id": provider.id,
                "tags": tags_ids,
                "org": organization.id if organization is not None else None,
                "is_custom": True,
                "predefined": False,
            }
        )
        serializer.is_valid(raise_exception=True)
        return serializer.save(created_by=resolve_author(kwargs.get("user")))

    def export_entity(self, instance) -> dict:
        return self.serializer_class(instance).data

    def find_existing(self, data, id_mapper, org_id: int | None = None):
        filters, null_filters = create_filters(data, self.compared_fields)
        provider_filter_field = f"{self.provider_field}__name"

        return (
            self.model_class.objects.filter(
                **filters,
                **null_filters,
                **{provider_filter_field: data.get("provider_name")},
            )
            .filter(self.get_org_scope_q(org_id))
            .first()
        )

    def _get_tags(self, data: dict, id_mapper: IDMapper) -> list[int]:
        old_tag_ids = data.pop("tags", [])
        new_tag_ids = []

        for old_id in old_tag_ids:
            new_tag_ids.append(id_mapper.get(self.tag_entity, old_id))

        return new_tag_ids


class LLMModelStrategy(BaseProviderModelStrategy):
    entity_type = EntityType.LLM_MODEL
    tag_entity = EntityType.LLM_MODEL_TAG
    model_class = LLMModel
    serializer_class = LLMModelImportSerializer
    provider_field = "llm_provider"
    compared_fields = ("name", "predefined", "description", "is_visible", "is_custom", "org")


class EmbeddingModelStrategy(BaseProviderModelStrategy):
    entity_type = EntityType.EMBEDDING_MODEL
    tag_entity = EntityType.EMBEDDING_MODEL_TAG
    model_class = EmbeddingModel
    serializer_class = EmbeddingModelImportSerializer
    provider_field = "embedding_provider"
    compared_fields = ("name", "predefined", "is_visible", "is_custom", "org")
