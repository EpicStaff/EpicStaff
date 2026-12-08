from __future__ import annotations

from typing import Literal, TypedDict

from agents.services.node_surface_service import NodeCombinedSurface
from src.shared.models import CombinedSurfaceKnowledgeData
from tables.models.graph_models import BaseNode, Graph
from tables.models.knowledge_models.collection_models import SourceCollection


class KnowledgeSearchConfigWarning(TypedDict):
    """A session warning: a node's knowledge collection has no search config set."""

    type: Literal["knowledge_collection_without_search_config"]
    node_id: int
    node_name: str
    node_type: str
    collection_id: int
    # None when the collection could not be looked up; `reason` then names it by id.
    collection_name: str | None
    reason: str


class SurfaceKnowledgeWarningService:
    """Flags surfaces whose knowledge collection has no search config set.

    Mirrors BaseNodePayloadService._build_collection_spec exactly: a
    CombinedSurfaceKnowledgeData entry with all search-config fields None is
    silently dropped there, so it must be surfaced here as a session-start
    warning instead.
    """

    def build_warnings(
        self, graph: Graph, node_surfaces: list[NodeCombinedSurface]
    ) -> list[KnowledgeSearchConfigWarning]:
        """Return one warning per node of the flow and collection it has no search config for.

        Args:
            graph: The flow being run. Only its own nodes are checked, not its subflows'.
            node_surfaces: The combined surfaces of the flow's task and agent nodes; those
                of other flows (the run's subflows) are ignored.
        """
        unconfigured_entries = [
            (node_surface.node, knowledge)
            for node_surface in node_surfaces
            if node_surface.node.graph_id == graph.pk
            for knowledge in node_surface.surface.knowledge
            if self._has_no_search_config(knowledge)
        ]

        collection_names = self._resolve_collection_names(unconfigured_entries)

        return [
            self._build_warning(node, knowledge, collection_names)
            for node, knowledge in unconfigured_entries
        ]

    def _has_no_search_config(self, knowledge: CombinedSurfaceKnowledgeData) -> bool:
        return (
            knowledge.naive_search_config is None
            and knowledge.graph_basic_search_config is None
            and knowledge.graph_local_search_config is None
            and knowledge.graph_global_search_config is None
            and knowledge.graph_drift_search_config is None
        )

    def _resolve_collection_names(
        self, entries: list[tuple[BaseNode, CombinedSurfaceKnowledgeData]]
    ) -> dict[int, str]:
        if not entries:
            return {}
        collection_ids = {knowledge.collection for _, knowledge in entries}
        return dict(
            SourceCollection.objects.filter(pk__in=collection_ids).values_list(
                "pk", "collection_name"
            )
        )

    def _build_warning(
        self,
        node: BaseNode,
        knowledge: CombinedSurfaceKnowledgeData,
        collection_names: dict[int, str],
    ) -> KnowledgeSearchConfigWarning:
        node_type = node.__class__.__name__
        node_name = node.node_name or node_type
        collection_name = collection_names.get(knowledge.collection)
        collection_label = collection_name or f"#{knowledge.collection}"
        return {
            "type": "knowledge_collection_without_search_config",
            "node_id": node.pk,
            "node_name": node_name,
            "node_type": node_type,
            "collection_id": knowledge.collection,
            "collection_name": collection_name,
            "reason": (
                f"Knowledge collection '{collection_label}', used by '{node_name}', has "
                "no search configuration set and will not be available to the agent."
            ),
        }
