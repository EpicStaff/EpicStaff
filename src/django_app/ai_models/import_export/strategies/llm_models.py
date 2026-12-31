from django.db.models import Q
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.utils import create_filters, resolve_import_organization
from rbac.authorship import resolve_author
from rbac.models.enums import ResourceType
from tables.services.secrets.secret_use_checks import (
    check_embedding_model_write,
    check_llm_model_write,
)

from ai_models.import_export.serializers.llm_models import (
    EmbeddingModelImportSerializer,
    LLMModelImportSerializer,
)
from ai_models.import_export.strategies.secret_use_checked import SecretUseCheckedStrategy
from ai_models.models import EmbeddingModel, LLMModel, Provider


class BaseProviderModelStrategy(SecretUseCheckedStrategy):
    resource_type = ResourceType.LLM_CONFIGS
    model_class = None
    serializer_class = None
    tag_entity = None
    provider_field = "provider"
    # The columns a reuse lookup compares, next to the provider name: every column the
    # export carries besides the id, tags and provider. `org` is the source
    # organization's id, so another organization's custom model matches none of them;
    # `find_existing` then looks for the importing organization's own row by name.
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
        org_id = organization.id if organization is not None else None
        tags_ids = self._get_tags(data, id_mapper)
        provider_name = data.pop("provider_name")
        provider = Provider.objects.get(name=provider_name)
        serializer = self.serializer_class(
            data={
                **data,
                "provider_id": provider.id,
                "tags": tags_ids,
                "org": org_id,
                "is_custom": True,
                "predefined": False,
            }
        )
        serializer.is_valid(raise_exception=True)
        self._check_secret_use(
            serializer.validated_data, id_mapper._secret_actor_of(kwargs.get("user"), org_id)
        )
        return serializer.save(created_by=resolve_author(kwargs.get("user")))

    def export_entity(self, instance) -> dict:
        return self.serializer_class(instance).data

    def find_existing(self, data, id_mapper, org_id: int | None = None):
        """Return the row equal to the entry, else the organization's own of that name and provider.

        The name is what a run sends to the provider, so an import never renames a model to
        make it unique: the organization's row of the same name and provider, which the
        database allows only once, is the same model whatever its other columns hold.
        """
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
            or self.model_class.objects.filter(
                org=resolve_import_organization(org_id),
                name=data.get("name"),
                **{provider_filter_field: data.get("provider_name")},
            ).first()
        )

    def find_same_named(self, data: dict):
        """Return any row of the entry's name and provider, of whichever organization, or None.

        A config is matched for reuse by the name and provider of its model alone, so the
        import review can take such a row for the one an import would create. Never show it
        to a caller: it may be another organization's.
        """
        return self.model_class.objects.filter(
            name=data.get("name"), **{f"{self.provider_field}__name": data.get("provider_name")}
        ).first()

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
    secret_use_check = staticmethod(check_llm_model_write)
    compared_fields = ("name", "predefined", "description", "is_visible", "is_custom", "org")


class EmbeddingModelStrategy(BaseProviderModelStrategy):
    entity_type = EntityType.EMBEDDING_MODEL
    tag_entity = EntityType.EMBEDDING_MODEL_TAG
    model_class = EmbeddingModel
    serializer_class = EmbeddingModelImportSerializer
    provider_field = "embedding_provider"
    secret_use_check = staticmethod(check_embedding_model_write)
    compared_fields = ("name", "predefined", "is_visible", "is_custom", "org")
