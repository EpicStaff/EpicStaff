from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.strategies.base import EntityImportExportStrategy
from import_export.utils import create_filters
from rbac.models.enums import ResourceType

from ai_models.import_export.serializers.tags import (
    EmbeddingModelTagImportSerializer,
    LLMConfigTagImportSerializer,
    LLMModelTagImportSerializer,
)
from ai_models.models import EmbeddingModelTag, LLMConfigTag, LLMModelTag

# Every field a tag export carries besides its id. Tags are global rows shared by
# every organization (no org column), so reuse is not org-scoped.
COMPARED_FIELDS = ("name", "predefined")


class BaseTagStrategy(EntityImportExportStrategy):
    """A tag: a global row matched by its name and `predefined` flag.

    The base of the model tags here and of the flow tag in `tables`.
    """

    entity_type = None
    serializer_class = None
    model_class = None

    def get_instance(self, entity_id: int):
        return self.model_class.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance) -> dict:
        return {"id": instance.id, "name": instance.name}

    def extract_dependencies_from_instance(self, instance):
        return {}

    def create_entity(self, data, id_mapper: IDMapper, **kwargs):
        serializer = self.serializer_class(data=data)
        serializer.is_valid(raise_exception=True)
        return serializer.save()

    def export_entity(self, instance) -> dict:
        return self.serializer_class(instance).data

    def find_existing(self, data, id_mapper, org_id: int | None = None):
        filters, null_filters = create_filters(data, COMPARED_FIELDS)

        return (
            self.model_class.objects.filter(**filters, **null_filters)
            .filter(self.get_org_scope_q(org_id))
            .first()
        )


class LLMModelTagStrategy(BaseTagStrategy):
    entity_type = EntityType.LLM_MODEL_TAG
    resource_type = ResourceType.LLM_CONFIGS
    serializer_class = LLMModelTagImportSerializer
    model_class = LLMModelTag


class EmbeddingModelTagStrategy(BaseTagStrategy):
    entity_type = EntityType.EMBEDDING_MODEL_TAG
    resource_type = ResourceType.LLM_CONFIGS
    serializer_class = EmbeddingModelTagImportSerializer
    model_class = EmbeddingModelTag


class LLMConfigTagStrategy(BaseTagStrategy):
    entity_type = EntityType.LLM_CONFIG_TAG
    resource_type = ResourceType.LLM_CONFIGS
    serializer_class = LLMConfigTagImportSerializer
    model_class = LLMConfigTag
