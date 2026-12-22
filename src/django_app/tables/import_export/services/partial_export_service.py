from collections import defaultdict
from dataclasses import dataclass, field

from tables.import_export.constants import IMPORT_VERSION
from tables.import_export.enums import EntityType
from tables.import_export.export_exclusions import ExcludedEntity, ExcludedEntityRecorder
from tables.import_export.permissions import ExportAccessPolicy
from tables.import_export.registry import EntityRegistry
from tables.import_export.serializers.graph import EdgeImportSerializer
from tables.import_export.strategies.custom_library import (
    assert_custom_libraries_readable,
    trim_custom_library_versions,
)
from tables.models.graph_models import Edge

# Map bulk-save list_key -> EntityType for strategy lookup.
# Start/end nodes are intentionally excluded: they are structural and every
# graph already has them, so they are not part of partial export/import.
LIST_KEY_TO_ENTITY_TYPE: dict[str, EntityType] = {
    "python_node_list": EntityType.PYTHON_NODE,
    "audio_transcription_node_list": EntityType.AUDIO_TRANSCRIPTION_NODE,
    "file_extractor_node_list": EntityType.FILE_EXTRACTOR_NODE,
    "key_value_node_list": EntityType.KEY_VALUE_NODE,
    "telegram_trigger_node_list": EntityType.TELEGRAM_TRIGGER_NODE,
    "webhook_trigger_node_list": EntityType.WEBHOOK_TRIGGER_NODE,
    "decision_table_node_list": EntityType.DECISION_TABLE_NODE,
    "classification_decision_table_node_list": EntityType.CLASSIFICATION_DECISION_TABLE_NODE,
    "subgraph_node_list": EntityType.SUBGRAPH_NODE,
    "graph_note_list": EntityType.NOTE_NODE,
    "schedule_trigger_node_list": EntityType.SCHEDULE_TRIGGER_NODE,
    "knowledge_node_list": EntityType.KNOWLEDGE_NODE,
    "agent_node_list": EntityType.AGENT_NODE,
    "task_node_list": EntityType.TASK_NODE,
}


@dataclass
class NodeRef:
    entity_type: EntityType
    node_id: int


@dataclass
class PartialExportResult:
    data: dict = field(default_factory=dict)
    errors: list[dict] = field(default_factory=list)
    excluded: list[ExcludedEntity] = field(default_factory=list)

    @property
    def has_errors(self) -> bool:
        return bool(self.errors)


class GraphPartialExportService:
    """
    Export one or several nodes from a graph together with their dependencies.

    When multiple nodes are exported, edges between those nodes
    are included in the result so the selection can be
    re-imported as a coherent unit.

    Node and edge ids come from the caller, so they are resolved inside
    ``org_id`` only: an id owned by another organisation is reported exactly
    like an id that does not exist. With ``_graph_id`` they are resolved inside
    that flow only, the same way: a node or edge of another flow is not found.

    A node or edge id that is not found is collected rather than raised -- callers
    should check ``result.has_errors`` before using ``result.data``. A custom library
    the export cannot carry is raised (see ``trim_custom_library_versions`` and
    ``assert_custom_libraries_readable``).
    """

    def __init__(self, registry: EntityRegistry):
        self.registry = registry

    def export(
        self,
        node_refs: list[NodeRef],
        *,
        org_id: int,
        edge_ids: list[int] | None = None,
        policy: ExportAccessPolicy,
        _graph_id: int | None = None,
    ) -> PartialExportResult:
        result = PartialExportResult()
        exclusions = ExcludedEntityRecorder(policy, org_id)

        if not node_refs:
            result.errors.append({"error": "No nodes provided for export."})
            return result

        # Pass 1: resolve node instances
        node_instances: list[tuple[EntityType, object]] = []

        for ref in node_refs:
            strategy = self.registry.get_strategy(ref.entity_type)
            instance = strategy.get_instance(ref.node_id)

            # Every exportable node carries its graph; strategies take no org,
            # so ownership is checked here, where the caller's ids enter.
            if (
                instance is None
                or instance.graph.org_id != org_id
                or (_graph_id is not None and instance.graph_id != _graph_id)
            ):
                result.errors.append(
                    {
                        "node_id": ref.node_id,
                        "entity_type": ref.entity_type,
                        "error": f"Node with id={ref.node_id} not found.",
                    }
                )
                continue

            node_instances.append((ref.entity_type, instance))

        if not node_instances:
            return result

        # Pass 2: export nodes and collect all transitive dependencies,
        # excluding the GRAPH entity itself (nodes are being exported standalone)
        collected: dict[str, dict[int, object]] = defaultdict(dict)

        for entity_type, instance in node_instances:
            self._collect(
                entity_type=entity_type,
                entity_id=instance.id,
                collected=collected,
                org_id=org_id,
                exclusions=exclusions,
                exclude_graphs=True,
            )
        result.excluded = exclusions.excluded

        # Pass 3: include explicitly requested edges
        if edge_ids:
            edges = Edge.objects.filter(id__in=edge_ids, graph__org_id=org_id)
            if _graph_id is not None:
                edges = edges.filter(graph_id=_graph_id)
            edges = list(edges)
            missing = set(edge_ids) - {e.id for e in edges}
            for eid in missing:
                result.errors.append({"edge_id": eid, "error": f"Edge with id={eid} not found."})
            if edges:
                collected["edge_list"] = {e.id: e for e in edges}

        # Pass 4: serialize everything; the version lets the import convert the file
        # when a later release changes the format, as it does a full export.
        result.data = {**self._serialize(collected, org_id), "version": IMPORT_VERSION}
        assert_custom_libraries_readable(result.data, policy)
        trim_custom_library_versions(result.data)
        return result

    def _collect(
        self,
        entity_type: str,
        entity_id: int,
        collected: dict,
        org_id: int,
        exclusions: ExcludedEntityRecorder,
        exclude_graphs: bool = False,
    ) -> None:
        """Recursively collect entity and its dependencies."""
        if entity_id in collected[entity_type]:
            return

        strategy = self.registry.get_strategy(entity_type)
        instance = strategy.get_instance(entity_id)
        if instance is None:
            return

        collected[entity_type][entity_id] = instance

        dependencies = self._extract_dependencies(strategy, instance, org_id)

        for dep_type, dep_ids in dependencies.items():
            if exclude_graphs and dep_type == EntityType.GRAPH:
                continue
            # Copy-paste stays in one org: a pasted link relinks to the same collection.
            if dep_type == EntityType.SOURCE_COLLECTION:
                continue
            for dep_id in dep_ids:
                if not exclusions.admits(dep_type, dep_id):
                    continue
                self._collect(
                    entity_type=dep_type,
                    entity_id=dep_id,
                    collected=collected,
                    org_id=org_id,
                    exclusions=exclusions,
                    exclude_graphs=exclude_graphs,
                )

        # Marked above so a cycle stops; moved after its dependencies here because
        # the partial import goes in file order and maps a label's parent first.
        collected[entity_type][entity_id] = collected[entity_type].pop(entity_id)

    # Dependencies reached from an org-owned node can be shared rows (built-in
    # tools) that carry other organisations' data, so strategies with an
    # org-scoped variant get the caller's org, as in DependencyCollector.
    @staticmethod
    def _extract_dependencies(strategy, instance, org_id: int) -> dict[str, list[int]]:
        extractor = getattr(strategy, "extract_org_scoped_dependencies", None)
        if extractor is not None:
            return extractor(instance, org_id)
        return strategy.extract_dependencies_from_instance(instance)

    @staticmethod
    def _export_entity(strategy, instance, org_id: int) -> dict:
        exporter = getattr(strategy, "export_entity_org_scoped", None)
        if exporter is not None:
            return exporter(instance, org_id)
        return strategy.export_entity(instance)

    def _serialize(self, collected: dict, org_id: int) -> dict:
        """Serialize all collected instances to exportable dicts."""
        result = {}

        for entity_type, instances in collected.items():
            # Edges are serialized separately — they use a dedicated serializer
            if entity_type == "edge_list":
                result["edge_list"] = [EdgeImportSerializer(e).data for e in instances.values()]
                continue

            strategy = self.registry.get_strategy(entity_type)
            result[entity_type] = [
                self._export_entity(strategy, instance, org_id) for instance in instances.values()
            ]

        return result
