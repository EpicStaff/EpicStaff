from collections import defaultdict
from dataclasses import dataclass, field

from tables.exceptions import ExportCycleError
from tables.import_export.constants import IMPORT_VERSION, MAIN_ENTITY_KEY
from tables.import_export.enums import EntityType
from tables.import_export.export_exclusions import ExcludedEntity, ExcludedEntityRecorder
from tables.import_export.permissions import ExportAccessPolicy
from tables.import_export.registry import EntityRegistry
from tables.import_export.strategies.custom_library import (
    assert_custom_libraries_readable,
    trim_custom_library_versions,
)


@dataclass
class ExportResult:
    data: dict = field(default_factory=dict)
    excluded: list[ExcludedEntity] = field(default_factory=list)


class ExportService:
    def __init__(self, registry: EntityRegistry):
        self.registry = registry

    def export_entities(
        self,
        entity_type: EntityType,
        entity_ids: list[int],
        org_id: int | None = None,
        *,
        policy: ExportAccessPolicy,
        include_knowledge: bool = False,
    ) -> ExportResult:
        """Export entities of one type; see `export_selection`."""
        return self.export_selection(
            {entity_type: entity_ids},
            main_entity=entity_type,
            org_id=org_id,
            policy=policy,
            include_knowledge=include_knowledge,
        )

    def export_selection(
        self,
        entity_ids_by_type: dict[EntityType, list[int]],
        *,
        main_entity: str,
        org_id: int | None,
        policy: ExportAccessPolicy,
        include_knowledge: bool = False,
    ) -> ExportResult:
        """Export entities with their dependencies, leaving out those `policy` denies.

        A dependency several entities share is exported once, whatever their types.
        The requested entities themselves are never filtered; only dependencies
        reached from them are, and anything reachable only through a denied
        dependency is dropped with it.
        """
        collector = DependencyCollector(
            self.registry, org_id=org_id, policy=policy, include_knowledge=include_knowledge
        )

        for entity_type, entity_ids in entity_ids_by_type.items():
            for entity_id in entity_ids:
                collector.collect(entity_type, entity_id)

        data = collector.to_dict()
        assert_custom_libraries_readable(data, policy)
        trim_custom_library_versions(data)
        data[MAIN_ENTITY_KEY] = main_entity
        data["version"] = IMPORT_VERSION
        return ExportResult(data=data, excluded=collector.excluded)


class DependencyCollector:
    """Recursively collects all dependencies for export"""

    def __init__(
        self,
        registry: EntityRegistry,
        org_id: int | None = None,
        *,
        policy: ExportAccessPolicy,
        include_knowledge: bool = False,
    ):
        self.registry = registry
        self.org_id = org_id
        self.collected = defaultdict(dict)
        self._exclusions = ExcludedEntityRecorder(registry, policy, org_id)
        self._path: list[tuple[str, int]] = []
        self._include_knowledge = include_knowledge

    @property
    def excluded(self) -> list[ExcludedEntity]:
        return self._exclusions.excluded

    def collect(self, entity_type: str, entity_id: int):
        """Recursively collect entity and all its dependencies"""

        if entity_id in self.collected[entity_type]:
            return

        entity_key = (entity_type, entity_id)
        if entity_key in self._path:
            cycle_start_index = self._path.index(entity_key)
            raise ExportCycleError([*self._path[cycle_start_index:], entity_key])

        # append/pop bracket the whole body: an entity leaves `_path` only once its
        # own subtree is done, so a diamond-shaped dependency reached twice (once
        # per branch) isn't mistaken for a cycle.
        try:
            self._path.append(entity_key)

            strategy = self.registry.get_strategy(entity_type)
            instance = strategy.get_instance(entity_id)

            if not instance:
                return

            dependencies = self._extract_dependencies(strategy, instance)

            for dep_type, dep_ids in dependencies.items():
                # A collection travels only inside an archive; elsewhere a link
                # relinks by id on import.
                if dep_type == EntityType.SOURCE_COLLECTION and not self._include_knowledge:
                    continue
                for dep_id in dep_ids:
                    if not self._exclusions.admits(dep_type, dep_id):
                        continue
                    self.collect(dep_type, dep_id)

            self.collected[entity_type][entity_id] = instance
        finally:
            self._path.pop()

    def _extract_dependencies(self, strategy, instance) -> dict[str, list[int]]:
        extractor = getattr(strategy, "extract_org_scoped_dependencies", None)
        if extractor is not None and self.org_id is not None:
            return extractor(instance, self.org_id)
        return strategy.extract_dependencies_from_instance(instance)

    def to_dict(self) -> dict:
        """Convert collected entities to exportable dict"""
        result = {}

        for entity_type, instances in self.collected.items():
            strategy = self.registry.get_strategy(entity_type)
            result[entity_type] = [
                self._export_entity(strategy, instance) for instance in instances.values()
            ]

        return result

    def _export_entity(self, strategy, instance) -> dict:
        exporter = getattr(strategy, "export_entity_org_scoped", None)
        if exporter is not None and self.org_id is not None:
            return exporter(instance, self.org_id)
        return strategy.export_entity(instance)
