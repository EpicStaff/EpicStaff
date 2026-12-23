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
from tables.services.rag_lookup_service import RagLookup, RagLookupService
from tables.services.rag_registry import RAG_TYPE_REGISTRY

# NaiveRagStatus and GraphRagStatus share their values, so one enum covers both types.
_RagStatus = NaiveRag.NaiveRagStatus
_OUTDATED_STATUS = _RagStatus.OUTDATED

# Why a RAG without a usable index is not searched, by its status, and what the user can
# do about it. Whether it is searched is decided by RagLookupService, not by these.
_NOT_SEARCHED_EXPLANATIONS: dict[str, tuple[str, str]] = {
    # Never indexed, or every indexed document was removed (a graph keeps its old index).
    _RagStatus.NEW: (
        "it has no indexed documents",
        "Index its documents so that the run can search it.",
    ),
    _RagStatus.PROCESSING: (
        "it is being indexed",
        "Run the flow again when indexing has finished.",
    ),
    _RagStatus.FAILED: (
        "its indexing failed",
        "Index it again so that the run can search it.",
    ),
    _RagStatus.CANCELLED: (
        "its indexing was cancelled",
        "Index it again so that the run can search it.",
    ),
}
# A RAG with no index whatever its status, e.g. one outdated by an embedder change before
# it was ever indexed.
_NOT_SEARCHED_FALLBACK = ("it has no index to search", "Index it so that the run can search it.")

# A searched RAG whose last indexing did not finish: the run searches the index the RAG
# has so far, built by an earlier indexing or, for a naive RAG, by the documents this one
# already embedded (its first indexing may be the one that did not finish). Outdated RAGs
# have their own warning; completed and partial ones none (a partial RAG's failed
# documents are shown on the collection itself).
_PREVIOUS_INDEX_EXPLANATIONS: dict[str, tuple[str, str]] = {
    _RagStatus.PROCESSING: (
        "it is being indexed",
        "Run the flow again when indexing has finished to search the new index.",
    ),
    _RagStatus.FAILED: (
        "its last indexing failed",
        "Index it again so that searches use the current documents.",
    ),
    _RagStatus.CANCELLED: (
        "its last indexing was cancelled",
        "Index it again so that searches use the current documents.",
    ),
}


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


class _RagStatusFields(TypedDict):
    node_id: int
    node_name: str
    node_type: str
    flow_id: int
    flow_name: str | None
    collection_id: int
    collection_name: str | None
    rag_type: Literal["naive", "graph"]
    rag_id: int
    rag_status: str


class _RagStatusWarningFields(_RagStatusFields):
    reason: str


class NotSearchedKnowledgeWarning(_RagStatusWarningFields):
    """A session warning: a node of the run does not search a surface collection, as no RAG
    of the collection of a searched type has a usable index (see RagLookupService)."""

    type: Literal["knowledge_rag_not_searched"]


class PreviousIndexKnowledgeWarning(_RagStatusWarningFields):
    """A session warning: a node of the run searches a RAG whose last indexing did not
    finish (failed, cancelled or still running), so it answers from the index it has so far."""

    type: Literal["knowledge_rag_searched_with_previous_index"]


KnowledgeRagWarning = (
    OutdatedKnowledgeWarning | NotSearchedKnowledgeWarning | PreviousIndexKnowledgeWarning
)


@dataclass(frozen=True)
class _RagUse:
    node: BaseNode
    rag_type: str
    rag: NaiveRag | GraphRag
    collection_id: int


@dataclass(frozen=True)
class _WarningLabels:
    node_name: str
    node_type: str
    flow_name: str | None
    collection_name: str | None
    # How `reason` names the collection, the node and the RAG type.
    collection_label: str
    node_label: str
    rag_type_label: str


class OutdatedKnowledgeWarningService:
    """Warns at session start about knowledge a run searches in an old index or not at all.

    The RAG is resolved exactly as the run resolves it: a task or agent node's surface
    searches `RagLookupService.searchable_rags` of each collection it has a search config
    for (see BaseNodePayloadService._build_search_config_entries), and a knowledge node
    searches the RAG it names, whatever its state.

    A RAG gets at most one warning per node, chosen by whether it has a usable index and
    then by its status, which has one value:
    - no usable index (surface collections only): `knowledge_rag_not_searched`;
    - outdated: `knowledge_rag_outdated` (surface and knowledge nodes); an outdated RAG
      still answers from the documents it indexed last time;
    - failed, cancelled or processing (surface collections only):
      `knowledge_rag_searched_with_previous_index`;
    - completed or partial: none.
    """

    def build_warnings(
        self,
        graph: Graph,
        subflow_ids: Iterable[int],
        node_surfaces: list[NodeCombinedSurface],
    ) -> list[KnowledgeRagWarning]:
        """Return the knowledge warnings of the flow and its subflows.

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

        surface_searches = self._surface_searches(node_surfaces)
        rag_lookups = self._lookup_surface_rags(surface_searches)

        surface_uses = self._surface_searched_rag_uses(surface_searches, rag_lookups)
        # No deduplication needed: a node's combined surface lists each collection once,
        # and a knowledge node names one RAG.
        outdated_uses = [
            rag_use
            for rag_use in surface_uses + self._knowledge_node_rag_uses(graph_ids)
            if rag_use.rag.rag_status == _OUTDATED_STATUS
        ]
        previous_index_uses = [
            rag_use
            for rag_use in surface_uses
            if rag_use.rag.rag_status in _PREVIOUS_INDEX_EXPLANATIONS
        ]
        not_searched_uses = self._surface_not_searched_rag_uses(surface_searches, rag_lookups)
        collection_names = self._resolve_collection_names(
            graph, outdated_uses + previous_index_uses + not_searched_uses
        )

        def labels(rag_use: _RagUse) -> _WarningLabels:
            return self._labels(rag_use, graph, flow_names, collection_names)

        warnings: list[KnowledgeRagWarning] = [
            self._build_outdated_warning(rag_use, labels(rag_use)) for rag_use in outdated_uses
        ]
        warnings += [
            self._build_previous_index_warning(rag_use, labels(rag_use))
            for rag_use in previous_index_uses
        ]
        warnings += [
            self._build_not_searched_warning(rag_use, labels(rag_use))
            for rag_use in not_searched_uses
        ]
        return warnings

    def _resolve_flow_names(self, graph: Graph, subflow_ids: Iterable[int]) -> dict[int, str]:
        flow_names = {graph.pk: graph.name}
        subflow_ids = set(subflow_ids) - {graph.pk}
        if subflow_ids:
            flow_names.update(Graph.objects.filter(pk__in=subflow_ids).values_list("pk", "name"))
        return flow_names

    def _surface_searches(
        self, node_surfaces: list[NodeCombinedSurface]
    ) -> list[tuple[BaseNode, int, str]]:
        # One (node, collection id, RAG type) per RAG type a node's surface collection is
        # searched by.
        return [
            (node_surface.node, knowledge.collection, rag_type)
            for node_surface in node_surfaces
            for knowledge in node_surface.surface.knowledge
            for rag_type in self._searched_rag_types(knowledge)
        ]

    @staticmethod
    def _lookup_surface_rags(
        surface_searches: list[tuple[BaseNode, int, str]],
    ) -> dict[str, RagLookup]:
        # One query per RAG type that has collections; a type with none issues no query.
        return {
            rag_type: RagLookupService.lookup_rags(
                descriptor.model,
                {
                    collection_id
                    for _, collection_id, searched_type in surface_searches
                    if searched_type == rag_type
                },
                descriptor.id_field,
            )
            for rag_type, descriptor in RAG_TYPE_REGISTRY.items()
        }

    @staticmethod
    def _surface_searched_rag_uses(
        surface_searches: list[tuple[BaseNode, int, str]], rag_lookups: dict[str, RagLookup]
    ) -> list[_RagUse]:
        # The run skips a RAG without an embedder, so it never searches one.
        rag_uses = []
        for node, collection_id, rag_type in surface_searches:
            rag = rag_lookups[rag_type].searchable.get(collection_id)
            if rag is not None and rag.embedder_id is not None:
                rag_uses.append(_RagUse(node, rag_type, rag, collection_id))
        return rag_uses

    @staticmethod
    def _surface_not_searched_rag_uses(
        surface_searches: list[tuple[BaseNode, int, str]], rag_lookups: dict[str, RagLookup]
    ) -> list[_RagUse]:
        rag_uses = []
        for node, collection_id, rag_type in surface_searches:
            rag = rag_lookups[rag_type].skipped.get(collection_id)
            if rag is not None:
                rag_uses.append(_RagUse(node, rag_type, rag, collection_id))
        return rag_uses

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
    def _resolve_collection_names(graph: Graph, rag_uses: list[_RagUse]) -> dict[int, str]:
        if not rag_uses:
            return {}
        # Only the flow's organization's names: a collection of another organization is
        # named by id, never by its name.
        return dict(
            SourceCollection.objects.filter(
                pk__in={rag_use.collection_id for rag_use in rag_uses}, org_id=graph.org_id
            ).values_list("pk", "collection_name")
        )

    @staticmethod
    def _labels(
        rag_use: _RagUse,
        graph: Graph,
        flow_names: dict[int, str],
        collection_names: dict[int, str],
    ) -> _WarningLabels:
        node = rag_use.node
        node_type = node.__class__.__name__
        node_name = node.node_name or node_type
        # A subflow moved to the recycle bin after the surfaces were loaded has no name
        # left to look up.
        flow_name = flow_names.get(node.graph_id)
        collection_name = collection_names.get(rag_use.collection_id)

        node_label = f"'{node_name}'"
        if node.graph_id != graph.pk:
            node_label += f" in flow '{flow_name or f'#{node.graph_id}'}'"

        return _WarningLabels(
            node_name=node_name,
            node_type=node_type,
            flow_name=flow_name,
            collection_name=collection_name,
            collection_label=collection_name or f"#{rag_use.collection_id}",
            node_label=node_label,
            rag_type_label=RAG_TYPE_REGISTRY[rag_use.rag_type].label,
        )

    @staticmethod
    def _build_outdated_warning(
        rag_use: _RagUse, labels: _WarningLabels
    ) -> OutdatedKnowledgeWarning:
        # Sorted by code: jsonb does not keep the order the reasons were added in.
        reasons = "; ".join(
            str(detail).rstrip(".") for _, detail in sorted(rag_use.rag.outdated_reasons.items())
        )
        reasons_label = f" ({reasons})" if reasons else ""

        return {
            "type": "knowledge_rag_outdated",
            "node_id": rag_use.node.pk,
            "node_name": labels.node_name,
            "node_type": labels.node_type,
            "flow_id": rag_use.node.graph_id,
            "flow_name": labels.flow_name,
            "collection_id": rag_use.collection_id,
            "collection_name": labels.collection_name,
            "rag_type": rag_use.rag_type,
            "rag_id": rag_use.rag.pk,
            "outdated_reasons": dict(rag_use.rag.outdated_reasons),
            "reason": (
                f"The {labels.rag_type_label} of knowledge collection "
                f"'{labels.collection_label}', used by {labels.node_label}, is "
                f"outdated{reasons_label}. "
                "Re-index it so that searches use the current documents."
            ),
        }

    @staticmethod
    def _build_previous_index_warning(
        rag_use: _RagUse, labels: _WarningLabels
    ) -> PreviousIndexKnowledgeWarning:
        rag_status = rag_use.rag.rag_status
        explanation, advice = _PREVIOUS_INDEX_EXPLANATIONS[rag_status]
        return {
            "type": "knowledge_rag_searched_with_previous_index",
            **OutdatedKnowledgeWarningService._rag_status_fields(rag_use, labels),
            "reason": (
                f"The {labels.rag_type_label} of knowledge collection "
                f"'{labels.collection_label}', used by {labels.node_label}, is searched in "
                f"the index it has so far, as {explanation}. Results may be incomplete or "
                f"out of date. {advice}"
            ),
        }

    @staticmethod
    def _build_not_searched_warning(
        rag_use: _RagUse, labels: _WarningLabels
    ) -> NotSearchedKnowledgeWarning:
        rag_status = rag_use.rag.rag_status
        explanation, advice = _NOT_SEARCHED_EXPLANATIONS.get(rag_status, _NOT_SEARCHED_FALLBACK)
        return {
            "type": "knowledge_rag_not_searched",
            **OutdatedKnowledgeWarningService._rag_status_fields(rag_use, labels),
            "reason": (
                f"The {labels.rag_type_label} of knowledge collection "
                f"'{labels.collection_label}', used by {labels.node_label}, is not searched "
                f"in this run: {explanation}. {advice}"
            ),
        }

    @staticmethod
    def _rag_status_fields(rag_use: _RagUse, labels: _WarningLabels) -> _RagStatusFields:
        return {
            "node_id": rag_use.node.pk,
            "node_name": labels.node_name,
            "node_type": labels.node_type,
            "flow_id": rag_use.node.graph_id,
            "flow_name": labels.flow_name,
            "collection_id": rag_use.collection_id,
            "collection_name": labels.collection_name,
            "rag_type": rag_use.rag_type,
            "rag_id": rag_use.rag.pk,
            "rag_status": rag_use.rag.rag_status,
        }
