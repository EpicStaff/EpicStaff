from copy import deepcopy

from ai_models.domain.specs import ModelKind
from ai_models.models import DecisionConfig, EmbeddingConfig, LLMConfig
from ai_models.repository import CatalogRepository
from ai_models.services.config_validation import ConfigValidationService
from ai_models.services.decision_config_review import DecisionConfigReviewService
from django.db.models import Field, Q
from rbac.authorship import resolve_author
from rest_framework.exceptions import ValidationError
from src.shared.decision_models.base import LLM_PROVIDER

from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.serializers.configs import (
    DecisionConfigImportSerializer,
    EmbeddingConfigImportSerializer,
    LLMConfigImportSerializer,
)
from tables.import_export.strategies.base import EntityImportExportStrategy
from tables.import_export.utils import create_filters, ensure_unique_identifier
from tables.services.secrets import SecretUseDeniedError
from tables.services.secrets.exceptions import ModelEndpointNotSettableError
from tables.services.secrets.secret_use_checks import (
    SecretUseCheck,
    check_decision_config_write,
    check_embedding_config_write,
    check_llm_config_write,
)
from tables.services.secrets.secret_use_service import SecretActor


class _SecretUseCheckedStrategy(EntityImportExportStrategy):
    """A config strategy whose `create_entity` gates what it stores like an API write."""

    # The API write path's Secret Use check of this config type, run on every config the
    # import creates; None for a type whose import carries no secret and no endpoint.
    secret_use_check: SecretUseCheck | None = None

    def _check_secret_use(self, data: dict, actor: SecretActor | None) -> None:
        if self.secret_use_check is None:
            return
        # Import has no request to read the actor from. Without a user there is no
        # one to hold secrets:USE, so a config with markers is denied. Each config is a
        # write of its own: the first config refused for lacking Use ends the import,
        # naming its secrets only.
        try:
            # Import always creates the config, so every marker and endpoint in it is new.
            self.secret_use_check(actor, None, data)
        except (SecretUseDeniedError, ModelEndpointNotSettableError) as denial:
            # Raised as a validation error, like every other rejection in this
            # strategy, so a caller handling the strategy's errors sees one kind.
            # It leaves the import's transaction, rolling it back.
            raise ValidationError(denial.field_errors()) from denial


class BaseConfigStrategy(_SecretUseCheckedStrategy):
    entity_type: EntityType
    model_entity_type: EntityType
    tag_entity: EntityType | None = None

    config_model = None
    serializer_class = None

    @property
    def model_class(self):
        return self.serializer_class.model_class

    @property
    def provider_field(self):
        return self.serializer_class.provider_field

    @property
    def model_fk_field(self):
        return self.serializer_class.model_fk_field

    @property
    def model_fk_id_field(self):
        return f"{self.model_fk_field}_id"

    def get_instance(self, entity_id: int):
        return self.config_model.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance) -> dict:
        return {"id": instance.id, "name": instance.custom_name}

    def extract_dependencies_from_instance(self, instance):
        deps: dict[str, list[int]] = {
            self.model_entity_type: [getattr(instance, self.model_fk_field).id]
        }

        if self.tag_entity:
            tag_ids = list(instance.tags.values_list("id", flat=True))

            if tag_ids:
                deps[self.tag_entity] = tag_ids

        return deps

    def get_org_scope_q(self, org_id: int) -> Q:
        if org_id is None:
            return Q()
        return Q(org_id=org_id)

    def create_entity(self, data, id_mapper: IDMapper, **kwargs):
        org_id = kwargs.get("org_id")
        if "custom_name" in data:
            existing_names = self.config_model.objects.filter(org_id=org_id).values_list(
                "custom_name", flat=True
            )
            data["custom_name"] = ensure_unique_identifier(
                base_name=data["custom_name"],
                existing_names=existing_names,
            )

        old_tag_ids = data.pop("tags", [])
        tag_overrides = {}

        if self.tag_entity and old_tag_ids:
            new_tag_ids = [id_mapper.get_or_none(self.tag_entity, oid) for oid in old_tag_ids]
            tag_overrides["tags"] = [nid for nid in new_tag_ids if nid is not None]

        resolved_fks = self.remap_foreign_keys(data, id_mapper)
        serializer = self.serializer_class(
            data={**data, **resolved_fks, **tag_overrides, "org": org_id}
        )
        serializer.is_valid(raise_exception=True)
        self._check_secret_use(
            serializer.validated_data, id_mapper._secret_actor_of(kwargs.get("user"), org_id)
        )
        return serializer.save(created_by=resolve_author(kwargs.get("user")))

    def export_entity(self, instance) -> dict:
        return self.serializer_class(instance).data

    def find_existing(self, data, id_mapper, org_id: int | None = None):
        data_copy = deepcopy(data)
        fk_filters = self.resolve_fk_filters(data_copy, id_mapper)
        compared_fields = self._compared_fields()
        filters, null_filters = create_filters(data_copy, [field.name for field in compared_fields])

        return (
            self.config_model.objects.filter(
                **filters,
                **null_filters,
                **fk_filters,
                **self._defaults_for_missing_fields(data_copy, compared_fields),
            )
            .filter(self.get_org_scope_q(org_id))
            .first()
        )

    def _compared_fields(self) -> list[Field]:
        """Return the config's columns a reuse lookup compares: those the import stores.

        The config's own non-relation columns the import serializer writes. The model
        is matched by resolve_fk_filters; org, secret and author are not compared, and
        neither is a key the file carries beyond these (created_at, a column of a newer
        version, a lookup path).
        """
        writable_field_names = {
            name for name, field in self.serializer_class().fields.items() if not field.read_only
        }
        return [
            field
            for field in self.config_model._meta.concrete_fields
            if not field.primary_key
            and not field.is_relation
            and field.name in writable_field_names
        ]

    def _defaults_for_missing_fields(self, data: dict, compared_fields: list[Field]) -> dict:
        """Filter missing imported fields on the value create_entity would store for them.

        A file from an older version lacks fields added since. Its config is created
        with each such field's model default, so only a config holding those defaults
        is equivalent. Without this an older file would reuse a config whose newer
        settings (e.g. a reasoning effort) differ from what the file describes.
        """
        filters = {}
        for field in compared_fields:
            if field.name in data:
                continue
            default = field.get_default()
            if default is None:
                filters[f"{field.name}__isnull"] = True
            else:
                filters[field.name] = default
        return filters

    def remap_foreign_keys(self, data: dict, id_mapper: IDMapper) -> dict:
        old_model_id = data.pop(self.model_fk_field, None)
        return {"model_id": id_mapper.get_or_none(self.model_entity_type, old_model_id)}

    def resolve_fk_filters(self, data: dict, id_mapper: IDMapper) -> dict:
        old_model_id = data.pop(self.model_fk_field, None)
        new_model_id = id_mapper.get_or_none(self.model_entity_type, old_model_id)
        model = self.model_class.objects.get(id=new_model_id)
        return {
            f"{self.model_fk_field}__{self.provider_field}__name": getattr(
                model, self.provider_field
            ).name,
            f"{self.model_fk_field}__name": model.name,
        }


class BaseCatalogConfigStrategy(BaseConfigStrategy):
    """A config whose `parameters` and `connection` the model catalog governs.

    The file's values are fitted to the config's model before they are stored: settings
    the model does not take and connection fields its provider does not declare are
    dropped, and values are kept as they are. So a file from an older catalog, or an older
    export version, imports, and a second import of it reuses the config.
    """

    model_kind: ModelKind

    def find_existing(self, data, id_mapper, org_id: int | None = None):
        # As it is, the entry matches a config a catalog update made stale since the
        # export; fitted, it matches the config an earlier import of the same file created.
        return super().find_existing(data, id_mapper, org_id) or super().find_existing(
            self._fitted(data, *self._catalog_names(data, id_mapper)), id_mapper, org_id
        )

    def create_entity(self, data, id_mapper: IDMapper, **kwargs):
        provider, model_name = self._catalog_names(data, id_mapper)
        data = self._fitted(data, provider, model_name)
        ConfigValidationService().validate_import(
            self.model_kind,
            provider,
            data["parameters"],
            data["connection"],
            kwargs.get("org_id"),
            # A marker naming a secret out of the importer's sight is refused like one
            # naming no secret.
            actor=id_mapper._secret_actor_of(kwargs.get("user"), kwargs.get("org_id")),
        )
        return super().create_entity(data, id_mapper, **kwargs)

    def _fitted(self, data: dict, provider: str, model_name: str) -> dict:
        service = ConfigValidationService()
        parameters = data.get("parameters", {})
        connection = data.get("connection", {})
        # A part that is no object is left for validate_import to refuse.
        if isinstance(parameters, dict):
            parameters = service.drop_unsupported(self.model_kind, provider, model_name, parameters)
        if isinstance(connection, dict):
            connection = service.drop_undeclared_connection_fields(
                self.model_kind, provider, connection
            )
        return {**data, "parameters": parameters, "connection": connection}

    def _catalog_names(self, data: dict, id_mapper: IDMapper) -> tuple[str, str]:
        """Return the provider and model name of the model row the entry maps to; empty without one."""
        model = (
            self.model_class.objects.select_related(self.provider_field)
            .filter(pk=id_mapper.get_or_none(self.model_entity_type, data.get(self.model_fk_field)))
            .first()
        )
        provider = getattr(model, self.provider_field, None)
        return (provider.name if provider else ""), (model.name if model else "")


class LLMConfigStrategy(BaseCatalogConfigStrategy):
    entity_type = EntityType.LLM_CONFIG
    model_entity_type = EntityType.LLM_MODEL
    tag_entity = EntityType.LLM_CONFIG_TAG
    config_model = LLMConfig
    serializer_class = LLMConfigImportSerializer
    model_kind = ModelKind.LLM
    secret_use_check = staticmethod(check_llm_config_write)

    def find_existing(self, data, id_mapper, org_id: int | None = None):
        # Match on the timeout the serializer would store, or every re-import of a file
        # with an out-of-range timeout would create another config.
        if "timeout" in data:
            timeout_field = self.serializer_class().fields["timeout"]
            try:
                timeout = timeout_field.run_validation(data["timeout"])
            except ValidationError as error:
                raise ValidationError({"timeout": error.detail}) from error
            data = {**data, "timeout": timeout}
        return super().find_existing(data, id_mapper, org_id=org_id)


class EmbeddingConfigStrategy(BaseCatalogConfigStrategy):
    entity_type = EntityType.EMBEDDING_CONFIG
    model_entity_type = EntityType.EMBEDDING_MODEL
    config_model = EmbeddingConfig
    serializer_class = EmbeddingConfigImportSerializer
    model_kind = ModelKind.EMBEDDING
    secret_use_check = staticmethod(check_embedding_config_write)


class BaseCustomNamedConfigStrategy(_SecretUseCheckedStrategy):
    """A config owned by one organization, named by `custom_name`, with no model row.

    Subclasses set `entity_type`, `config_model` and `serializer_class`. An import reuses
    a config of the same `custom_name` and `model_name` in the organization, and renames a
    new one whose name is taken.
    """

    config_model = None
    serializer_class = None

    def get_instance(self, entity_id: int):
        return self.config_model.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance) -> dict:
        return {"id": instance.id, "name": instance.custom_name}

    def extract_dependencies_from_instance(self, instance) -> dict:
        return {}

    def export_entity(self, instance) -> dict:
        return self.serializer_class(instance).data

    def get_org_scope_q(self, org_id: int) -> Q:
        if org_id is None:
            return Q()
        return Q(org_id=org_id)

    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs):
        org_id = kwargs.get("org_id")
        existing_names = self.config_model.objects.filter(org_id=org_id).values_list(
            "custom_name", flat=True
        )
        data["custom_name"] = ensure_unique_identifier(
            base_name=data["custom_name"],
            existing_names=existing_names,
        )
        serializer = self.serializer_class(data={**data, "org": org_id})
        serializer.is_valid(raise_exception=True)
        self._check_secret_use(
            serializer.validated_data, id_mapper._secret_actor_of(kwargs.get("user"), org_id)
        )
        return serializer.save(created_by=resolve_author(kwargs.get("user")))

    def find_existing(self, data: dict, id_mapper: IDMapper, org_id: int | None = None):
        custom_name = data.get("custom_name")
        model_name = data.get("model_name")
        if custom_name and model_name:
            return (
                self.config_model.objects.filter(custom_name=custom_name, model_name=model_name)
                .filter(self.get_org_scope_q(org_id))
                .first()
            )
        return None


class DecisionConfigStrategy(BaseCustomNamedConfigStrategy):
    """A decision model config, fitted to the model catalog before it is stored.

    A provider the catalog does not have for decision models is cleared with everything it
    governs, an unknown model is cleared alone, and connection fields the provider does not
    declare are dropped: the config is created and shows "needs review". The organization's
    limit refuses no import either; a blocked config keeps its values.
    """

    entity_type = EntityType.DECISION_CONFIG
    config_model = DecisionConfig
    serializer_class = DecisionConfigImportSerializer
    secret_use_check = staticmethod(check_decision_config_write)

    def extract_dependencies_from_instance(self, instance) -> dict:
        if instance.llm_config_id is None:
            return {}
        return {EntityType.LLM_CONFIG: [instance.llm_config_id]}

    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs):
        data = self._fitted(data, id_mapper)
        ConfigValidationService().validate_import(
            ModelKind.DECISION,
            data["provider"],
            {},
            data["connection"],
            kwargs.get("org_id"),
            # A marker naming a secret out of the importer's sight is refused like one
            # naming no secret.
            actor=id_mapper._secret_actor_of(kwargs.get("user"), kwargs.get("org_id")),
        )
        return super().create_entity(data, id_mapper, **kwargs)

    def find_existing(self, data: dict, id_mapper: IDMapper, org_id: int | None = None):
        fitted = self._fitted(data, id_mapper)
        # As it is, the entry matches a config a catalog update made stale since the
        # export; fitted, it matches the config an earlier import of the same file created.
        wanted = [
            self._identity(
                _text(entry.get("provider")),
                _text(entry.get("model_name")),
                entry.get("connection", {}),
            )
            for entry in (data, fitted)
        ]
        # Compared here, not in the query: a row may hold a name the catalog writes differently.
        candidates = self.config_model.objects.filter(
            custom_name=data.get("custom_name"), llm_config_id=fitted["llm_config"]
        ).filter(self.get_org_scope_q(org_id))
        return next(
            (
                config
                for config in candidates
                if self._identity(config.provider, config.model_name, config.connection) in wanted
            ),
            None,
        )

    @staticmethod
    def _identity(provider: str | None, model_name: str | None, connection: object) -> tuple:
        return (*DecisionConfigReviewService().catalog_names(provider, model_name), connection)

    @staticmethod
    def _fitted(data: dict, id_mapper: IDMapper) -> dict:
        """Return a copy of the file's entry as the import stores it, under catalog names."""
        fitted = {
            **data,
            # The file is untrusted: only an id mapped into the active org may land.
            "llm_config": id_mapper.get_or_none(EntityType.LLM_CONFIG, data.get("llm_config")),
            # Files exported before connection fields existed have none.
            "connection": data.get("connection", {}),
        }
        if data.get("provider") == LLM_PROVIDER:
            return fitted
        provider = DecisionConfigReviewService().provider(_text(data.get("provider")))
        if provider is None:
            return {
                **fitted,
                "provider": "",
                "model_name": None,
                "llm_config": None,
                "connection": {},
            }
        model_name = _text(data.get("model_name"))
        model = (
            CatalogRepository.default().model(ModelKind.DECISION, provider.name, model_name)
            if model_name
            else None
        )
        connection = fitted["connection"]
        # A connection that is no object is left for validate_import to refuse.
        if isinstance(connection, dict):
            connection = ConfigValidationService().drop_undeclared_connection_fields(
                ModelKind.DECISION, provider.name, connection
            )
        return {
            **fitted,
            "provider": provider.name,
            "model_name": model.name if model else None,
            "connection": connection,
        }


def _text(value: object) -> str | None:
    """Return a name of an untrusted file, None when it is no text: the catalog cannot know it."""
    return value if isinstance(value, str) else None
