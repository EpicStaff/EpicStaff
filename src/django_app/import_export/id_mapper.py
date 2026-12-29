from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from types import MappingProxyType

from django.db import transaction
from django.db.models import Model, QuerySet
from rbac.access.entity_permissions.reference_guard import EntityReferenceGuard
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.surface_rows import _surfaces_refused_anew
from tables.services.secrets.secret_use_service import SecretActor

from import_export.permissions import _ENTITY_PERMISSION_KINDS


@dataclass
class EntityMapping:
    """How one entity of the file landed. `replaced` is a created entity written over an
    existing row in place (a flow imported by uuid with replace on); the summary still
    counts it as created."""

    old_id: int
    new_id: int
    was_created: bool
    replaced: bool = False


class IDMapper:
    """How the entities of one import landed, and what the import had to drop on the way."""

    def __init__(self):
        self._mappings: dict[str, dict[int, EntityMapping]] = defaultdict(dict)
        # What the importer may do on the organization's items; None for a trusted
        # internal import, which may map the file onto any item of the organization.
        self._entity_permissions: EntityPermissionResolver | None = None
        # Items the flow being written references already, by kind code.
        self._already_referenced: Mapping[str, frozenset] = MappingProxyType({})
        # The importer as a writer of secret references, by (user, org id); see `_secret_actor_of`.
        self._secret_actors: dict[tuple[object, int | None], SecretActor | None] = {}
        # Ids the written rows will reference, by entity type; see `_note_references`.
        self._noted_references: dict[str, set[int]] = defaultdict(set)
        # True inside `_writing`, the only place an importer's rows may be written.
        self._is_writing = False
        # Existing surfaces judged by `_holds_file_access_of` so far, and those refused.
        self._judged_surface_ids: set[int] = set()
        self._refused_surface_ids: set[int] = set()
        self._warnings: list[str] = []
        # The file's entries an import left out, with their reason: the unsupported and
        # switched-off ones (`preparation.leave_out_skipped_entities`), then the ones the
        # import exclusions of the owner apps leave out (`hooks.register_import_exclusion`).
        self.skipped: list[dict] = []

    @classmethod
    def _for_importer(
        cls,
        entity_permissions: EntityPermissionResolver | None,
        *,
        already_referenced: Mapping[str, Iterable[int]] = MappingProxyType({}),
    ) -> "IDMapper":
        """Return a mapper that maps the file only onto existing items the importer may view.

        An item the importer cannot view is never reused or relinked: the file's entry
        lands as it would if the item did not exist, so an import tells nothing about it.
        An item the written flow references already is the exception (a version
        restore): keeping a reference needs nothing, as everywhere else.

        Args:
            already_referenced: Ids the flow being written references now, by kind code.
        """
        id_mapper = cls()
        id_mapper._entity_permissions = entity_permissions
        id_mapper._already_referenced = MappingProxyType(
            {kind_code: frozenset(ids) for kind_code, ids in already_referenced.items()}
        )
        return id_mapper

    def _may_reuse(self, item: Model) -> bool:
        """Whether the file may be mapped onto this existing row.

        No query for a row read through `_reusable`, which carries its mask.
        """
        kind = kind_for_model(type(item))
        if self._entity_permissions is None or kind is None:
            return True
        if item.pk in self._already_referenced.get(kind.code, ()):
            return True
        return self._entity_permissions.can(kind, item, Permission.READ)

    def _holds_file_access_of(self, surfaces: Iterable[Model]) -> bool:
        """Whether the importer may attach these existing surfaces anew: they give no file action it lacks.

        Mapping the file onto an existing surface attaches it to what the file creates,
        which counts as adding every row it has (spec 8.2); the rows are never exported,
        so the importer must hold them all. A trusted internal import holds everything.
        Each surface is judged once per import, in one query for the ones not judged yet.
        """
        if self._entity_permissions is None:
            return True
        surface_ids = {surface.pk for surface in surfaces}
        unjudged = surface_ids - self._judged_surface_ids
        if unjudged:
            self._refused_surface_ids |= _surfaces_refused_anew(
                MachineFileAccessCeiling(self._entity_permissions), unjudged
            )
            self._judged_surface_ids |= unjudged
        return not surface_ids & self._refused_surface_ids

    def _reusable(self, queryset: QuerySet) -> QuerySet:
        """Narrow existing rows to those the file may be mapped onto, in the same query."""
        kind = kind_for_model(queryset.model)
        if self._entity_permissions is None or kind is None:
            return queryset
        held = self._already_referenced.get(kind.code, frozenset())
        return self._entity_permissions.with_actions(kind, queryset).filter(
            self._entity_permissions._viewable_or_among(held)
        )

    @contextmanager
    def _writing(self) -> Iterator["IDMapper"]:
        """Open the transaction an importer writes in; its references are checked before it commits.

        Every import and version restore writes inside this block. On a clean exit the
        references noted inside it are checked all at once (`_assert_may_reference_noted`)
        while the transaction is still open, so a refusal rolls everything back. A
        mapper of an importer refuses to note a reference outside the block
        (`_note_references`), so no write can skip the check.

        Raises:
            EntityPermissionDeniedError: Some noted reference is refused.
        """
        with transaction.atomic():
            was_writing, self._is_writing = self._is_writing, True
            try:
                yield self
                self._assert_may_reference_noted()
            finally:
                self._is_writing = was_writing

    def _note_references(self, targets: Mapping[str, Iterable[int | None]]) -> None:
        """Remember the existing items a written row will reference, by entity type.

        Checked all at once when `_writing` ends. A trusted internal import notes nothing.

        Raises:
            RuntimeError: The mapper is an importer's and no `_writing` block is open, so
                the references would never be checked.
        """
        if self._entity_permissions is None:
            return
        if not self._is_writing:
            raise RuntimeError(
                "An importer's rows are written inside IDMapper._writing(), which checks "
                "the references they hold before the transaction commits."
            )
        for entity_type, entity_ids in targets.items():
            self._noted_references[entity_type].update(entity_ids)

    def _assert_may_reference_noted(self) -> None:
        """Refuse the write when a row references an existing item the importer may not reference.

        One check for every row written so far, one query per kind. An item this import
        created is the importer's own and needs nothing. One it reused or relinked is
        one the importer may view (`_may_reuse`), so what is refused here is an item in
        view lacking the kind's reference action, such as a subflow the importer cannot
        run. Asks nothing again of the references it has checked.

        Raises:
            EntityPermissionDeniedError: Names the refused items (at most
                `NAMED_DENIED_LIMIT`); the caller's
                transaction rolls back, so nothing of the file is stored.
        """
        noted, self._noted_references = self._noted_references, defaultdict(set)
        if self._entity_permissions is None or not noted:
            return
        EntityReferenceGuard(self._entity_permissions).assert_may_reference(
            {
                _ENTITY_PERMISSION_KINDS[entity_type]: entity_ids
                - set(self.get_created_ids(entity_type))
                for entity_type, entity_ids in noted.items()
            },
            already_referenced=self._already_referenced,
        )

    def _secret_actor_of(self, user, org_id: int | None) -> "SecretActor | None":
        """Return the importer as the actor whose secret references are checked; None without a user.

        Built once per import, so the organization's secrets are read once for all the
        rows the file creates, not once per row.
        """
        key = (user, org_id)
        if key not in self._secret_actors:
            self._secret_actors[key] = SecretActor.for_user(user, org_id)
        return self._secret_actors[key]

    def add_warning(self, warning: str) -> None:
        """Record something the import changed or dropped; the import answer lists it."""
        self._warnings.append(warning)

    @property
    def warnings(self) -> list[str]:
        return list(self._warnings)

    def map(
        self,
        entity_type: str,
        old_id: int,
        new_id: int,
        was_created: bool = True,
        *,
        replaced: bool = False,
    ):
        self._mappings[entity_type][old_id] = EntityMapping(
            old_id=old_id, new_id=new_id, was_created=was_created, replaced=replaced
        )

    def get(self, entity_type: str, old_id: int) -> int:
        if entity_type not in self._mappings or old_id not in self._mappings[entity_type]:
            raise ValueError(f"No mapping found for {entity_type}:{old_id}")
        return self._mappings[entity_type][old_id].new_id

    def get_or_none(self, entity_type: str, old_id: int) -> int | None:
        mapping = self._mappings[entity_type].get(old_id)
        return mapping.new_id if mapping else None

    def has_mapping(self, entity_type: str, old_id: int) -> bool:
        return old_id in self._mappings[entity_type]

    def was_created(self, entity_type: str, old_id: int) -> bool:
        if entity_type not in self._mappings or old_id not in self._mappings[entity_type]:
            raise ValueError(f"No mapping found for {entity_type}:{old_id}")
        return self._mappings[entity_type][old_id].was_created

    def was_replaced(self, entity_type: str, old_id: int) -> bool:
        mapping = self._mappings[entity_type].get(old_id)
        return mapping is not None and mapping.replaced

    def get_created_count(self, entity_type: str) -> int:
        return sum(1 for mapping in self._mappings[entity_type].values() if mapping.was_created)

    def get_reused_count(self, entity_type: str) -> int:
        return sum(1 for mapping in self._mappings[entity_type].values() if not mapping.was_created)

    def get_new_ids(self, entity_type: str) -> list[int]:
        return [mapping.new_id for mapping in self._mappings[entity_type].values()]

    def get_created_ids(self, entity_type: str) -> list[int]:
        return [
            mapping.new_id
            for mapping in self._mappings[entity_type].values()
            if mapping.was_created
        ]

    def get_reused_ids(self, entity_type: str) -> list[int]:
        return [
            mapping.new_id
            for mapping in self._mappings[entity_type].values()
            if not mapping.was_created
        ]

    def get_detailed_summary(self, registry) -> dict:
        """Return the import answer: per entity type what was created and reused, plus `warnings`."""
        summary = {}

        for entity_type in self._mappings:
            if not registry.has_strategy(entity_type):
                continue

            strategy = registry.get_strategy(entity_type)

            created_mappings = [m for m in self._mappings[entity_type].values() if m.was_created]
            reused_mappings = [m for m in self._mappings[entity_type].values() if not m.was_created]

            summary[entity_type] = {
                "total": len(self._mappings[entity_type]),
                "created": {
                    "count": len(created_mappings),
                    "items": [self._serialize_entity(strategy, m.new_id) for m in created_mappings],
                },
                "reused": {
                    "count": len(reused_mappings),
                    "items": [self._serialize_entity(strategy, m.new_id) for m in reused_mappings],
                },
            }

        summary["warnings"] = self.warnings
        return summary

    def _serialize_entity(self, strategy, entity_id):
        instance = strategy.get_instance(entity_id)
        if not instance:
            return {"id": entity_id, "error": "Not found"}

        return strategy.get_preview_data(instance)
