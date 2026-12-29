from django.db.models import Q
from rbac.authorship import resolve_author

from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.schemas import ImportSettings
from tables.import_export.serializers.label import LabelImportSerializer
from tables.import_export.strategies.base import EntityImportExportStrategy
from tables.models.label_models import Label
from tables.services.label_names import indexed_label_name

# Any unknown scope in a file is crafted or corrupt and is read as a flow label.
_IMPORTABLE_SCOPES = set(Label.Scope.values)


def _imported_scope(data: dict) -> str:
    scope = data.get("scope")
    return scope if scope in _IMPORTABLE_SCOPES else Label.Scope.FLOW


def _imported_parent_id(data: dict, id_mapper: IDMapper, scope: str) -> int | None:
    """The mapped parent, or None when it is missing or in another tree.

    Label trees never mix scopes; a file that parents a label under one of another
    scope is crafted, and the label is imported at the top level instead.
    """
    old_parent_id = data.get("parent")
    parent_id = id_mapper.get_or_none(EntityType.LABEL, old_parent_id) if old_parent_id else None
    if parent_id is None or not Label.objects.filter(id=parent_id, scope=scope).exists():
        return None
    return parent_id


def _imported_name(data: dict, parent_id: int | None, scope: str) -> str:
    """The file's name, or "<name> #1" for a top-level Tool label named like a built-in.

    Always "#1", so a re-import finds the label the first import created.
    """
    name = data["name"]
    clashes = (
        scope == Label.Scope.TOOL
        and parent_id is None
        and Label.objects.filter(
            org__isnull=True, scope=scope, parent__isnull=True, name__iexact=name
        ).exists()
    )
    return indexed_label_name(name, set()) if clashes else name


def _require_org(org_id: int | None) -> None:
    # A label without an organization is a built-in one: an import never makes or reuses it.
    if org_id is None:
        raise ValueError("Labels can only be imported into an organization (org_id is None).")


class LabelStrategy(EntityImportExportStrategy):
    entity_type = EntityType.LABEL
    serializer_class = LabelImportSerializer

    def get_instance(self, entity_id: int):
        return Label.objects.filter(id=entity_id).first()

    def extract_dependencies_from_instance(self, instance: Label):
        if instance.parent_id:
            return {EntityType.LABEL: [instance.parent_id]}
        return {}

    def get_preview_data(self, instance: Label) -> dict:
        return {"id": instance.id, "name": instance.name}

    def export_entity(self, instance: Label) -> dict:
        return LabelImportSerializer(instance).data

    def skipped_by(self, settings: ImportSettings | None) -> bool:
        return settings is not None and not settings.import_labels

    def import_entity(
        self, data, id_mapper, is_main=False, settings: ImportSettings = None, **kwargs
    ):
        if self.skipped_by(settings):
            return None
        return super().import_entity(data, id_mapper, is_main, settings=settings, **kwargs)

    def find_existing(self, data: dict, id_mapper: IDMapper, org_id: int | None = None):
        _require_org(org_id)
        scope = _imported_scope(data)
        parent_id = _imported_parent_id(data, id_mapper, scope)
        return (
            Label.objects.filter(
                name=_imported_name(data, parent_id, scope), parent_id=parent_id, scope=scope
            )
            .filter(self.get_org_scope_q(org_id))
            .first()
        )

    def get_org_scope_q(self, org_id: int) -> Q:
        _require_org(org_id)
        return Q(org_id=org_id)

    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs) -> Label:
        org_id = kwargs.get("org_id")
        _require_org(org_id)
        scope = _imported_scope(data)
        parent_id = _imported_parent_id(data, id_mapper, scope)
        label, _ = Label.objects.get_or_create(
            name=_imported_name(data, parent_id, scope),
            parent_id=parent_id,
            org_id=org_id,
            scope=scope,
            defaults={
                "metadata": data.get("metadata") or {},
                "created_by": resolve_author(kwargs.get("user")),
            },
        )
        return label
