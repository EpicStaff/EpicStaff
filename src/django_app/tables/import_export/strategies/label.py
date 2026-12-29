from typing import Literal

from django.db.models import Q
from import_export.constants import DEPENDENCY_ORDER
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.preparation import lookup_entry_label, shape_error_label
from import_export.schemas import ImportSettings
from import_export.strategies.base import EntityImportExportStrategy
from rbac.authorship import resolve_author
from rbac.models.enums import ResourceType

from tables.import_export.constants import MAX_IMPORTED_LABELS
from tables.import_export.serializers.label import LabelImportSerializer
from tables.models.label_models import MAX_LABEL_DEPTH, Label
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


# A label is created under the permission of its own tree, like the label endpoints
# (labels/, tool-labels/, agent-labels/, surface-labels/). A scope the importer reads
# as a flow label (unknown or missing) falls back to `LabelStrategy.resource_type`.
_SCOPE_RESOURCE_TYPES: dict[str, ResourceType] = {
    Label.Scope.FLOW: ResourceType.FLOWS,
    Label.Scope.TOOL: ResourceType.TOOLS,
    Label.Scope.AGENT: ResourceType.AGENTS,
    Label.Scope.SURFACE: ResourceType.SURFACES,
}


def _require_org(org_id: int | None) -> None:
    # A label without an organization is a built-in one: an import never makes or reuses it.
    if org_id is None:
        raise ValueError("Labels can only be imported into an organization (org_id is None).")


def _label_field_errors(export_data: dict) -> list[str]:
    """List the fields of the Label entries that the strategy could not look up or store.

    A Label value that is not a list of objects is the framework's shape error, not one
    of these.
    """
    label_entries = export_data[EntityType.LABEL]
    if not isinstance(label_entries, list) or not all(
        isinstance(entry, dict) for entry in label_entries
    ):
        return []
    errors = []
    max_length = Label._meta.get_field("name").max_length
    for entry in label_entries:
        label = shape_error_label(EntityType.LABEL, entry)
        if not _is_int(entry.get("id")):
            errors.append(f"{label}: id must be an integer.")
        name = entry.get("name")
        # PostgreSQL text cannot hold a NUL character.
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name) > max_length
            or "\x00" in name
        ):
            errors.append(f"{label}: name must be a string of 1 to {max_length} characters.")
        for field_name in ("scope", "parent"):
            if isinstance(entry.get(field_name), (dict, list)):
                errors.append(f"{label}: {field_name} must not be an object or a list.")
    return errors


def _label_tree_errors(export_data: dict) -> list[str]:
    """Refuse a file with too many labels, or with one nested deeper than allowed.

    Depth is counted the way the import nests labels: in file order, under whatever label
    the parent's id maps to by then, once per LABEL step of DEPENDENCY_ORDER. Repeated ids
    and parent loops in a crafted file therefore count as deep as they would be stored.
    """
    label_entries = export_data.get(EntityType.LABEL, [])
    if len(label_entries) > MAX_IMPORTED_LABELS:
        return [f"The file has {len(label_entries)} labels; the limit is {MAX_IMPORTED_LABELS}."]
    depth_by_id: dict[int, int] = {}
    for _ in range(DEPENDENCY_ORDER.count(EntityType.LABEL)):
        for entry in label_entries:
            depth = depth_by_id.get(entry.get("parent"), 0) + 1
            if depth > MAX_LABEL_DEPTH:
                label = lookup_entry_label(EntityType.LABEL, entry)
                return [f"{label}: labels can be nested at most {MAX_LABEL_DEPTH} levels deep."]
            depth_by_id[entry["id"]] = depth
    return []


def _is_int(value) -> bool:
    return type(value) is int


class LabelStrategy(EntityImportExportStrategy):
    entity_type = EntityType.LABEL
    resource_type = ResourceType.FLOWS
    serializer_class = LabelImportSerializer

    def get_instance(self, entity_id: int):
        return Label.objects.filter(id=entity_id).first()

    def shape_errors(
        self,
        export_data: dict,
        *,
        stage: Literal["before_conversion", "after_conversion"],
    ) -> list[str]:
        """Before conversion: the fields a Label entry is looked up and stored by.

        After it: the number of labels and how deep they nest.
        """
        if stage == "before_conversion":
            return _label_field_errors(export_data)
        return _label_tree_errors(export_data)

    def created_resource_type(self, entry: dict) -> ResourceType | None:
        return _SCOPE_RESOURCE_TYPES.get(entry.get("scope"), self.resource_type)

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
