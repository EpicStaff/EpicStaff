from __future__ import annotations

from rbac.authorship import OMIT_AUTHORSHIP_CONTEXT_KEY

from agents.models.surface_models import AgentInlineSurface, InlineSurface
from agents.serializers.inline_surface_serializers import (
    AgentInlineSurfaceReadSerializer,
    InlineSurfaceReadSerializer,
)
from agents.serializers.surface_serializers import (
    SurfaceReadSerializer,
)
from agents.services.surface_combine_service import SurfaceCombineService


class NodeSurfaceService:
    @staticmethod
    def build_combined_surface(node) -> dict:
        return SurfaceCombineService.combine(NodeSurfaceService._surface_dicts(node))

    @staticmethod
    def check_python_tool_names(node) -> None:
        """Fail when the node's surfaces give the agent two tools with one name.

        Runs the python tool part of the combine the run will do, so a node that
        saves also combines at run time, unless a shared surface changes later.

        Raises:
            SurfaceValidationError: Two different connections reach the agent under
                the same tool name.
        """
        SurfaceCombineService.combine_python_tools(NodeSurfaceService._surface_dicts(node))

    @staticmethod
    def _surface_dicts(node) -> list[dict]:
        # Combining reads only the surfaces' rules, so authorship is never loaded.
        surface_dicts = [
            SurfaceReadSerializer(surface, context={OMIT_AUTHORSHIP_CONTEXT_KEY: True}).data
            for surface in node.surface_list.all()
        ]

        inline_surface = getattr(node, "inline_surface", None)
        if isinstance(inline_surface, AgentInlineSurface):
            surface_dicts.append(AgentInlineSurfaceReadSerializer(inline_surface).data)
        elif isinstance(inline_surface, InlineSurface):
            surface_dicts.append(InlineSurfaceReadSerializer(inline_surface).data)
        return surface_dicts
