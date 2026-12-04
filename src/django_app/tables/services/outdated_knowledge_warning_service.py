from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, TypedDict

from agents.services.node_surface_service import NodeCombinedSurface
from src.shared.models import CombinedSurfaceKnowledgeData
from tables.models.graph_models import BaseNode, Graph, KnowledgeNode
from tables.models.knowledge_models.collection_models import SourceCollection
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.models.knowledge_models.naive_rag_models import NaiveRag
from tables.services.rag_lookup_service import RagLookupService
from tables.services.rag_registry import RAG_TYPE_REGISTRY

# NaiveRagStatus and GraphRagStatus share their values, so one constant covers both types.
_OUTDATED_STATUS = NaiveRag.NaiveRagStatus.OUTDATED


class OutdatedKnowledgeWarning(TypedDict):
    """A session warning: a node of the run searches a RAG whose index is outdated."""

    type: Literal["knowledge_rag_outdated"]
    node_id: int
    node_name: str
    node_type: str
    # The flow the node is in: the run's flow or one of its subflows.
    flow_id: int
    # None when the flow could not be looked up (binned after the surfaces were loaded).
    flow_name: str | None
    collection_id: int
    # None when the collection could not be looked up; `reason` then names it by id.
    collection_name: str | None
    rag_type: Literal["naive", "graph"]
    rag_id: int
    # The RAG's stored reasons, code to human-readable detail; empty when none were recorded.
    outdated_reasons: dict[str, str]
    reason: str


@dataclass(frozen=True)
class _RagUse:
    node: BaseNode
    rag_type: str
    rag: NaiveRag | GraphRag
    collection_id: int


class OutdatedKnowledgeWarningService:
    """Warns at session start about knowledge whose index a run searches while it is outdated.

    An outdated RAG still answers searches, from the documents it indexed last time, so a
    run searching it can be served a document that has since been removed or changed. The
    RAG is resolved exactly as the run resolves it: a task or agent node's surface searches
    `RagLookupService.latest_rags` of each collection it has a search config for (see
    BaseNodePayloadService._build_search_config_entries), and a knowledge node searches
    the RAG it names.
    """

    def build_warnings(
        self,
        graph: Graph,
        subflow_ids: Iterable[int],
        node_surfaces: list[NodeCombinedSurface],
    ) -> list[OutdatedKnowledgeWarning]:
        """Return one warning per node and outdated RAG it searches, in the flow and its subflows.

        Args:
            graph: The flow being run.
            subflow_ids: Ids of every flow the run reaches through Flow nodes, nested
                ones included. They are the run's own subflows, so they belong to the
                flow's organization.
            node_surfaces: The combined surfaces of the task and agent nodes of the flow
                and of every subflow in `subflow_ids`.
        """
        flow_names = self._resolve_flow_names(graph, subflow_ids)
        graph_ids = list(flow_names)

        rag_uses = self._surface_rag_uses(node_surfaces) + self._knowledge_node_rag_uses(graph_ids)
        # No deduplication needed: a node's combined surface lists each collection once,
        # and a knowledge node names one RAG.
        outdated_uses = [
            rag_use for rag_use in rag_uses if rag_use.rag.rag_status == _OUTDATED_STATUS
        ]
        collection_names = self._resolve_collection_names(outdated_uses)

        return [
            self._build_warning(rag_use, graph, flow_names, collection_names)
            for rag_use in outdated_uses
        ]

    def _resolve_flow_names(self, graph: Graph, subflow_ids: Iterable[int]) -> dict[int, str]:
        flow_names = {graph.pk: graph.name}
        subflow_ids = set(subflow_ids) - {graph.pk}
        if subflow_ids:
            flow_names.update(Graph.objects.filter(pk__in=subflow_ids).values_list("pk", "name"))
        return flow_names

    def _surface_rag_uses(self, node_surfaces: list[NodeCombinedSurface]) -> list[_RagUse]:
        searched_collections: list[tuple[BaseNode, int, str]] = [
            (node_surface.node, knowledge.collection, rag_type)
            for node_surface in node_surfaces
            for knowledge in node_surface.surface.knowledge
            for rag_type in self._searched_rag_types(knowledge)
        ]

        rags_by_type = {
            rag_type: RagLookupService.latest_rags(
                descriptor.model,
                {
                    collection_id
                    for _, collection_id, searched_type in searched_collections
                    if searched_type == rag_type
                },
                descriptor.id_field,
            )
            for rag_type, descriptor in RAG_TYPE_REGISTRY.items()
        }

        # The run skips a RAG without an embedder, so it never searches one.
        return [
            _RagUse(node, rag_type, rags_by_type[rag_type][collection_id], collection_id)
            for node, collection_id, rag_type in searched_collections
            if collection_id in rags_by_type[rag_type]
            and rags_by_type[rag_type][collection_id].embedder_id is not None
        ]

    @staticmethod
    def _searched_rag_types(knowledge: CombinedSurfaceKnowledgeData) -> list[str]:
        rag_types = []
        if knowledge.naive_search_config is not None:
            rag_types.append("naive")
        if (
            knowledge.graph_basic_search_config is not None
            or knowledge.graph_local_search_config is not None
            or knowledge.graph_global_search_config is not None
            or knowledge.graph_drift_search_config is not None
        ):
            rag_types.append("graph")
        return rag_types

    def _knowledge_node_rag_uses(self, graph_ids: list[int]) -> list[_RagUse]:
        knowledge_node_list = list(
            KnowledgeNode.objects.filter(
                graph_id__in=graph_ids,
                source_collection__isnull=False,
                rag_type__isnull=False,
                rag_id__isnull=False,
            ).order_by("pk")
        )

        rags_by_type = {}
        for rag_type, descriptor in RAG_TYPE_REGISTRY.items():
            rag_ids = {node.rag_id for node in knowledge_node_list if node.rag_type == rag_type}
            rags_by_type[rag_type] = (
                descriptor.model.objects.select_related("base_rag_type").in_bulk(rag_ids)
                if rag_ids
                else {}
            )

        rag_uses = []
        for node in knowledge_node_list:
            rag = rags_by_type.get(node.rag_type, {}).get(node.rag_id)
            # A RAG outside the node's collection fails the run instead of being searched.
            # Unlike the surface path, no embedder check: the node searches the RAG it names.
            if (
                rag is not None
                and rag.base_rag_type.source_collection_id == node.source_collection_id
            ):
                rag_uses.append(_RagUse(node, node.rag_type, rag, node.source_collection_id))
        return rag_uses

    @staticmethod
    def _resolve_collection_names(rag_uses: list[_RagUse]) -> dict[int, str]:
        if not rag_uses:
            return {}
        return dict(
            SourceCollection.objects.filter(
                pk__in={rag_use.collection_id for rag_use in rag_uses}
            ).values_list("pk", "collection_name")
        )

    @staticmethod
    def _build_warning(
        rag_use: _RagUse,
        graph: Graph,
        flow_names: dict[int, str],
        collection_names: dict[int, str],
    ) -> OutdatedKnowledgeWarning:
        node = rag_use.node
        node_type = node.__class__.__name__
        node_name = node.node_name or node_type
        # A subflow moved to the recycle bin after the surfaces were loaded has no name
        # left to look up.
        flow_name = flow_names.get(node.graph_id)
        collection_name = collection_names.get(rag_use.collection_id)

        collection_label = collection_name or f"#{rag_use.collection_id}"
        node_label = f"'{node_name}'"
        if node.graph_id != graph.pk:
            node_label += f" in flow '{flow_name or f'#{node.graph_id}'}'"

        # Sorted by code: jsonb does not keep the order the reasons were added in.
        reasons = "; ".join(
            str(detail).rstrip(".") for _, detail in sorted(rag_use.rag.outdated_reasons.items())
        )
        reasons_label = f" ({reasons})" if reasons else ""

        rag_type_label = RAG_TYPE_REGISTRY[rag_use.rag_type].label
        return {
            "type": "knowledge_rag_outdated",
            "node_id": node.pk,
            "node_name": node_name,
            "node_type": node_type,
            "flow_id": node.graph_id,
            "flow_name": flow_name,
            "collection_id": rag_use.collection_id,
            "collection_name": collection_name,
            "rag_type": rag_use.rag_type,
            "rag_id": rag_use.rag.pk,
            "outdated_reasons": dict(rag_use.rag.outdated_reasons),
            "reason": (
                f"The {rag_type_label} of knowledge collection '{collection_label}', used by "
                f"{node_label}, is outdated{reasons_label}. "
                "Re-index it so that searches use the current documents."
            ),
        }
