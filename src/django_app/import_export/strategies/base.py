from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, Literal

from django.db.models import Q
from rbac.models.enums import ResourceType
from user_audit.targets import TargetDescription

from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.schemas import ImportSettings

# `import_entity` was not told which existing row the entry maps onto.
_NOT_LOOKED_UP = object()


class EntityImportExportStrategy(ABC):
    entity_type: EntityType

    # True: an entry is reused when it matches an existing row, even as the
    # file's main entity. Every other type always creates its main entity.
    reuse_when_main: bool = False

    # The resource whose CREATE an import needs to create an entry of this type, the
    # same one its API viewset gates on; also what an import or export job of it is
    # gated on. None: an entry is created without a permission check (a node, created
    # as part of its flow, or a type with no import).
    resource_type: ResourceType | None = None

    # True: an entry carries files that travel as archive members next to export.json
    # (`write_archive_members`), so an export with such entries is written as a zip.
    archive_member: bool = False

    # The export option (a key of the export request, such as `include_knowledge`) that
    # must be switched on for an entry of this type to be bundled as a dependency. None:
    # it is always bundled. The entity a caller exports is bundled either way.
    export_option: str | None = None

    # True: a file holding entries of this type cannot be imported within a request,
    # only by an import job (`opened_sync_import` refuses its archive with
    # `UseImportJobError`).
    requires_import_job: bool = False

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

        A graph node's child row whose primary key the client gives keeps the one in
        `data` when `kwargs["keep_client_given_ids"]` is true and no row holds it yet
        (a version restore writes the version's node again); else it gets a new one.
        """

    def created_resource_type(self, entry: dict) -> ResourceType | None:
        """The resource whose CREATE an import needs to create `entry`.

        `resource_type`, unless the entry's own fields decide it.
        """
        return self.resource_type

    def order_entries(self, entries: list[dict]) -> list[dict]:
        """Return the file's entries of this type in the order the import creates them.

        File order, unless entries of this type depend on each other.
        """
        return entries

    def shape_errors(
        self,
        export_data: dict,
        *,
        stage: Literal["before_conversion", "after_conversion"],
    ) -> list[str]:
        """List where the file's entries of this type break what the import relies on.

        Untrusted input: never raises on a malformed entry, describes it instead. The
        errors of all strategies at one stage are refused together, as one 400.

        Args:
            stage: `before_conversion` joins the shape check the version conversions rely
                on (`convert_to_current_version`), which `prepare_import_data` repeats on
                the converted file; it is asked once per entity type the file holds, at
                that type's place in the check, so its errors are listed among that
                type's. `after_conversion` joins the checks `prepare_import_data` runs on
                the converted file.
        """
        return []

    def prepare(self, export_data: dict, *, organization_id: int | None) -> dict:
        """Return the file with this type's entries repaired for the import.

        Runs in `prepare_import_data`, once the file has passed every shape check. Returns
        `export_data` itself when nothing changes, otherwise a new dict; `export_data` is
        never modified.
        """
        return export_data

    def discard_created(self, created: list) -> None:
        """Undo what this strategy created outside the database transaction of a failed import.

        `created` is the list the strategy filled through `ImportContext.created_by(self)`
        during the import, in the order it added to it.
        """

    def skipped_by(self, settings: ImportSettings | None) -> bool:
        """Whether `settings` leave this type's entries out of the import entirely.

        A skipped entry creates nothing, so the importer needs no permission for it.
        """
        return False

    def import_entity(
        self,
        data: dict,
        id_mapper: IDMapper,
        is_main: bool = False,
        settings: ImportSettings = None,
        *,
        reusable: Any = _NOT_LOOKED_UP,
        **kwargs,
    ) -> Any:
        """Import one entry of the file: map it onto an existing row, or create it.

        Args:
            reusable: The existing row `find_reused` returned for this entry, or None
                to create it. A caller that has asked already passes the answer, so the
                entry is judged once; without it, it is asked here.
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
        existing = (
            self.find_reused(data, id_mapper, is_main=is_main, org_id=kwargs.get("org_id"))
            if reusable is _NOT_LOOKED_UP
            else reusable
        )
        if existing:
            return existing
        return self.create_entity(data, id_mapper, **create_kwargs)

    def find_reused(
        self, data: dict, id_mapper: IDMapper, *, is_main: bool, org_id: int | None
    ) -> Any | None:
        """Return the existing row an import reuses for this entry, or None when it creates one.

        The one reuse rule: the file's main entity is always created unless
        `reuse_when_main`, any other entry is reused when `_find_reusable` matches it.
        Writes nothing, so a section of the import review (`register_review_section`)
        can ask it too rather than keep a second copy of the rule.

        Args:
            id_mapper: Where the entries this one depends on landed (or, for the review,
                would land): `find_existing` matches some types on those rows.
        """
        if is_main and not self.reuse_when_main:
            return None
        return self._find_reusable(data, id_mapper, org_id=org_id)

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

    def describe_target(self, instance: Any) -> TargetDescription | None:
        """How a user-action record names `instance`; None lets the record read the row."""
        return None

    def get_preview_data(self, instance: Any) -> dict:
        """
        Return lightweight preview data for summary.
        Override for custom preview fields.
        """
        return {"id": instance.id}
