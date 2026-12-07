from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from django.db.models import Q
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.authorship import RENDER_FOR_NO_PERSON_CONTEXT_KEY
from rbac.scoping.entity_permission_mixins import _unowned_or_of_viewable_owner
from src.shared.models import CombinedSurfaceData
from tables.models.graph_models import AgentNode, TaskNode
from tables.services.machine_file_access.rows import _show_only_viewable_files

from agents.models.surface_models import AgentInlineSurface, InlineSurface
from agents.serializers.inline_surface_serializers import (
    AgentInlineSurfaceReadSerializer,
    InlineSurfaceReadSerializer,
)
from agents.serializers.surface_serializers import (
    SurfaceReadSerializer,
)
from agents.services.surface_combine_service import SurfaceCombineService, _with_name_withheld


@dataclass(frozen=True)
class NodeCombinedSurface:
    """A task or agent node with the surface its run combines from all its surfaces."""

    node: TaskNode | AgentNode
    surface: CombinedSurfaceData


class NodeSurfaceService:
    # What build_combined_surface reads from a task or agent node: prefetched so that
    # combining many nodes' surfaces does not cost a query per node.
    _COMBINE_PREFETCH_FIELDS = (
        "surface_list__python_tools",
        "surface_list__mcp_tools",
        "surface_list__storage_items",
        "surface_list__knowledge__naive_search_config",
        "surface_list__knowledge__graph_basic_search_config",
        "surface_list__knowledge__graph_local_search_config",
        "surface_list__knowledge__graph_global_search_config",
        "surface_list__knowledge__graph_drift_search_config",
        "inline_surface__python_tools",
        "inline_surface__mcp_tools",
        "inline_surface__storage_items",
        "inline_surface__knowledge__naive_search_config",
        "inline_surface__knowledge__graph_basic_search_config",
        "inline_surface__knowledge__graph_local_search_config",
        "inline_surface__knowledge__graph_global_search_config",
        "inline_surface__knowledge__graph_drift_search_config",
    )

    @staticmethod
    def build_combined_surface(node) -> dict:
        """Merge the node's attached surfaces and its inline surface into one."""
        return SurfaceCombineService.combine(NodeSurfaceService._surface_dicts(node))

    @staticmethod
    def load_combined_surfaces(graph_ids: Iterable[int]) -> list[NodeCombinedSurface]:
        """Combine the surfaces of every task and agent node of the given flows.

        The query count is fixed: it does not grow with the number of nodes.

        Returns:
            Task nodes first, then agent nodes, each in id order.
        """
        graph_ids = list(graph_ids)
        return [
            NodeCombinedSurface(
                node=node,
                surface=CombinedSurfaceData(**NodeSurfaceService.build_combined_surface(node)),
            )
            for node_model in (TaskNode, AgentNode)
            for node in node_model.objects.filter(graph_id__in=graph_ids)
            .prefetch_related(*NodeSurfaceService._COMBINE_PREFETCH_FIELDS)
            .order_by("pk")
        ]

    @staticmethod
    def _combined_surface_shown_to(node, resolver: EntityPermissionResolver) -> dict:
        """The node's combined surface as the principal may see it.

        Without the surfaces of agents the principal cannot view; a file the principal
        cannot view reads as a null `storage_file`.
        """
        shown = node.surface_list.filter(NodeSurfaceService._shown_surfaces(resolver))
        combined = SurfaceCombineService.combine(
            NodeSurfaceService._surface_dicts(node, surfaces=shown)
        )
        _show_only_viewable_files(combined["storage_items"], resolver)
        return combined

    @staticmethod
    def _shown_surfaces(resolver: EntityPermissionResolver) -> Q:
        """The filter for the shared surfaces whose content the principal may see: of no agent, or of one they can view."""
        return _unowned_or_of_viewable_owner(resolver, "agent", "owner_agent")

    @staticmethod
    def check_python_tool_names(node, *, _resolver: EntityPermissionResolver) -> None:
        """Fail when the node's surfaces give the agent two tools with one name.

        Runs the python tool part of the combine the run will do, so a node that
        saves also combines at run time, unless a shared surface changes later. Every
        surface is combined, as the run combines them all; a surface of an agent the
        caller cannot view is named only as "another surface".

        Raises:
            SurfaceValidationError: Two different connections reach the agent under
                the same tool name.
        """
        surfaces = NodeSurfaceService._surface_dicts(node)
        owner_ids = {surface.get("owner_agent") for surface in surfaces} - {None}
        viewable_owner_ids = _resolver._viewable_ids(kind_for("agent"), owner_ids)
        SurfaceCombineService.combine_python_tools(
            [
                surface
                if surface.get("owner_agent") in viewable_owner_ids | {None}
                else _with_name_withheld(surface)
                for surface in surfaces
            ]
        )

    @staticmethod
    def _surface_dicts(node, *, surfaces=None) -> list[dict]:
        if surfaces is None:
            surfaces = node.surface_list.all()
        # Combining reads only the surfaces' rules, so authorship is never loaded.
        surface_dicts = [
            SurfaceReadSerializer(surface, context={RENDER_FOR_NO_PERSON_CONTEXT_KEY: True}).data
            for surface in surfaces
        ]

        inline_surface = getattr(node, "inline_surface", None)
        if isinstance(inline_surface, AgentInlineSurface):
            surface_dicts.append(AgentInlineSurfaceReadSerializer(inline_surface).data)
        elif isinstance(inline_surface, InlineSurface):
            surface_dicts.append(InlineSurfaceReadSerializer(inline_surface).data)
        return surface_dicts
