from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from django.db.models import Q
from rbac.access.entity_permissions.reference_guard import EntityReferenceGuard

from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.schemas import ImportSettings

# The kind of item an imported row may reference that already exists in the organization.
_REFERENCED_KINDS = {
    EntityType.GRAPH: "flow",
    EntityType.AGENT_DEFINITION: "agent",
    EntityType.PYTHON_CODE_TOOL: "python_tool",
    EntityType.MCP_TOOL: "mcp_tool",
    EntityType.SOURCE_COLLECTION: "knowledge_source",
}


class EntityImportExportStrategy(ABC):
    entity_type: EntityType

    # True: an entry is reused when it matches an existing row, even as the
    # file's main entity. Every other type always creates its main entity.
    reuse_when_main: bool = False

    # Define these in a subclass to enable CSV export for the entity.
    # CSV_FIELDS: list of column names written to the CSV header.
    # csv_row_mapper: transforms a raw exported dict into a flat CSV row.
    CSV_FIELDS: list[str] | None = None
    csv_row_mapper: Callable[[dict], dict] | None = None

    @abstractmethod
    def get_instance(self, entity_id: int) -> Any | None:
        """Retrieve instance by ID"""

    @abstractmethod
    def extract_dependencies_from_instance(self, instance: Any) -> dict[str, list[int]]:
        """
        Extract dependencies from an instance.
        Returns: {entity_type: [id1, id2, ...]}
        """

    @abstractmethod
    def export_entity(self, instance: Any) -> dict:
        """Export single entity to dict"""

    @abstractmethod
    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs) -> Any:
        """Persist the imported entity and return it.

        A row this call inserts is authored by the importing user: pass
        `created_by=resolve_author(kwargs.get("user"))` to the write that creates it. A
        row it updates in place (a flow replaced by uuid) or reuses keeps its author, or
        the lack of one.

        A graph node that shows a "#N" badge takes `kwargs["node_number"]` when it is
        given, else the next number from the graph's counter: pass
        `node_number=kwargs.get("node_number")` to the write that creates it.
        """

    def import_entity(
        self,
        data: dict,
        id_mapper: IDMapper,
        is_main: bool = False,
        settings: ImportSettings = None,
        **kwargs,
    ) -> Any:
        """
        Standard import - checks for existing first.
        """
        old_id = data.get("id")

        if old_id and id_mapper.has_mapping(self.entity_type, old_id):
            existing_id = id_mapper.get(self.entity_type, old_id)
            existing = self.get_instance(existing_id)
            return existing

        # The exported created_by references a user id from the source
        # system; it may not exist here (e.g. its org was deleted), which
        # would otherwise fail FK validation in create_entity. Drop it;
        # create_entity authors the rows it inserts with the importing user.
        data = {k: v for k, v in data.items() if k != "created_by"}

        settings_kwargs = vars(settings) if settings is not None else {}
        create_kwargs = {**settings_kwargs, **kwargs}
        if is_main and not self.reuse_when_main:
            instance = self.create_entity(data, id_mapper, **create_kwargs)
        else:
            existing = self._find_reusable(data, id_mapper, org_id=kwargs.get("org_id"))
            if existing:
                return existing

            instance = self.create_entity(data, id_mapper, **create_kwargs)

        return instance

    def _find_reusable(self, data: dict, id_mapper: IDMapper, org_id: int | None) -> Any | None:
        """Return the existing row the entry is mapped onto, or None to create it.

        `find_existing`, minus an item the importer cannot view: the entry then lands
        exactly as it would if that item did not exist.
        """
        existing = self.find_existing(data, id_mapper, org_id=org_id)
        return existing if existing is not None and id_mapper._may_reuse(existing) else None

    def find_existing(
        self, data: dict, id_mapper: IDMapper, org_id: int | None = None
    ) -> Any | None:
        """
        Check if entity already exists. Override per entity type.
        Return existing instance or None.
        """
        return None

    def nested_entity_types(self, data: dict) -> tuple[EntityType, ...]:
        """Return entity types `create_entity` also creates for this entry.

        The import services gate a new entry on CREATE for its own type and for
        each of these, so a row created as part of another needs the same
        permission it would need on its own.
        """
        return ()

    def get_org_scope_q(self, org_id: int) -> Q:
        """Q applied to find_existing lookups to scope reuse to the active org.

        Default is global (no scoping). Override per org-scoped strategy.
        When org_id is None, returns Q() so direct/internal callers are
        unaffected.
        """
        return Q()

    @staticmethod
    def _assert_may_reference(
        id_mapper: IDMapper, targets: Mapping[EntityType, Iterable[int | None]]
    ) -> None:
        """Refuse a row that would reference an existing item the importer may not reference.

        `targets` are the ids the row will link to, after import. An item this import
        created is the importer's own and needs nothing. One it reused or relinked is
        one the importer may view (`IDMapper._may_reuse`), so what is refused here is
        an item in view lacking the kind's reference action, such as a subflow the
        importer cannot run. A trusted internal import checks nothing.

        Raises:
            EntityPermissionDeniedError: Names every refused item; the import's
                transaction rolls back, so nothing of the file is stored.
        """
        if id_mapper._entity_permissions is None:
            return
        EntityReferenceGuard(id_mapper._entity_permissions).assert_may_reference(
            {
                _REFERENCED_KINDS[entity_type]: set(entity_ids)
                - set(id_mapper.get_created_ids(entity_type))
                for entity_type, entity_ids in targets.items()
            },
            already_referenced=id_mapper._already_referenced,
        )

    def get_preview_data(self, instance: Any) -> dict:
        """
        Return lightweight preview data for summary.
        Override for custom preview fields.
        """
        return {"id": instance.id}
