from collections import defaultdict
from dataclasses import dataclass

from django.db.models import Model, QuerySet
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission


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
    def __init__(self):
        self._mappings: dict[str, dict[int, EntityMapping]] = defaultdict(dict)
        # What the importer may do on the organization's items; None for a trusted
        # internal import, which may map the file onto any item of the organization.
        self._entity_permissions: EntityPermissionResolver | None = None

    @classmethod
    def _for_importer(cls, entity_permissions: EntityPermissionResolver | None) -> "IDMapper":
        """Return a mapper that maps the file only onto existing items the importer may view.

        An item the importer cannot view is never reused or relinked: the file's entry
        lands as it would if the item did not exist, so an import tells nothing about it.
        """
        id_mapper = cls()
        id_mapper._entity_permissions = entity_permissions
        return id_mapper

    def _may_reuse(self, item: Model) -> bool:
        """Whether the file may be mapped onto this existing row."""
        kind = kind_for_model(type(item))
        if self._entity_permissions is None or kind is None:
            return True
        return self._entity_permissions.can(kind, item, Permission.READ)

    def _reusable(self, queryset: QuerySet) -> QuerySet:
        """Narrow existing rows to those the file may be mapped onto, in the same query."""
        kind = kind_for_model(queryset.model)
        if self._entity_permissions is None or kind is None:
            return queryset
        return queryset.filter(pk__in=self._entity_permissions.accessible(kind).values("pk"))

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

        return summary

    def _serialize_entity(self, strategy, entity_id):
        instance = strategy.get_instance(entity_id)
        if not instance:
            return {"id": entity_id, "error": "Not found"}

        return strategy.get_preview_data(instance)
