from __future__ import annotations

from django.db.models import BooleanField, Exists, ExpressionWrapper, OuterRef, Q
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from tools.models.python_code_tool_models import normalize_tool_variables

from agents.models.surface_models import (
    AgentInlineSurfacePythonTool,
    InlineSurfacePythonTool,
    SurfacePythonTool,
    ToolMode,
)
from agents.validators.surface_validator import required_user_inputs


class ToolConnectionImpactService:
    @staticmethod
    def find_broken_connections(
        tool, new_variables: object, org_id: int, *, _resolver: EntityPermissionResolver
    ) -> tuple[list[dict], bool]:
        """Return the tool's connections in `org_id` that `new_variables` would break.

        A connection breaks when the new variables make a user_input required that the
        tool did not require before, and the connection's settings do not set it. A
        denied tool has no connection, so its rows never break.

        Each entry names where the connection is: `surface` for a shared or owned
        surface, `flow` and `node` for a node's own surface, plus the `connection`
        name the agent sees and the `missing_settings`. Only places the caller can
        view are named: a shared surface, a surface of an agent the caller can view, a
        node of a flow the caller can view. Of the other broken connections only their
        existence is told, never their number.

        `new_variables` is the request's value, unchecked in shape, so it is read like a
        stored one: a value that is not a list counts as no variables.

        Only connections in `org_id` are checked. The result goes back to the caller, so
        a connection in another org is never named or counted, even when the same tool
        breaks it. The view passes the caller's active org; this service never resolves
        one itself.

        Returns:
            The named broken connections, and whether more break in places the caller
            cannot view.
        """
        newly_required = required_user_inputs(
            normalize_tool_variables(new_variables)
        ) - required_user_inputs(tool.declared_variables)
        if not newly_required:
            return [], False

        broken = []
        has_hidden_broken_connections = False
        for row in _allowed_connections(tool, org_id, _resolver):
            missing = sorted(
                name for name in newly_required if row.settings.get(name) in (None, "")
            )
            if not missing:
                continue
            if not row.shown:
                has_hidden_broken_connections = True
                continue
            broken.append(
                {**_location(row), "connection": row.name or tool.name, "missing_settings": missing}
            )
        return broken, has_hidden_broken_connections


def _allowed_connections(tool, org_id: int, resolver: EntityPermissionResolver) -> list:
    """The tool's allowed connections in `org_id`, each marked `shown` when the caller
    can view its place.

    Three queries, one per kind of surface; the place is judged inside each.
    """
    viewable_agents = resolver.accessible(kind_for("agent"))
    viewable_flows = resolver.accessible(kind_for("flow"))

    def shown_when(condition) -> ExpressionWrapper:
        return ExpressionWrapper(condition, output_field=BooleanField())

    def in_viewable_flow(graph_path: str) -> Exists:
        return Exists(viewable_flows.filter(pk=OuterRef(graph_path)))

    allowed = {"python_tool": tool, "mode": ToolMode.ALLOW}
    return [
        *SurfacePythonTool.objects.filter(**allowed, surface__org_id=org_id)
        .select_related("surface")
        .annotate(
            shown=shown_when(
                Q(surface__owner_agent__isnull=True)
                | Exists(viewable_agents.filter(pk=OuterRef("surface__owner_agent")))
            )
        )
        .order_by("pk"),
        *InlineSurfacePythonTool.objects.filter(
            **allowed, inline_surface__task_node__graph__org_id=org_id
        )
        .select_related("inline_surface__task_node__graph")
        .annotate(shown=shown_when(in_viewable_flow("inline_surface__task_node__graph")))
        .order_by("pk"),
        *AgentInlineSurfacePythonTool.objects.filter(
            **allowed, agent_inline_surface__agent_node__graph__org_id=org_id
        )
        .select_related("agent_inline_surface__agent_node__graph")
        .annotate(shown=shown_when(in_viewable_flow("agent_inline_surface__agent_node__graph")))
        .order_by("pk"),
    ]


def _location(row) -> dict:
    if isinstance(row, SurfacePythonTool):
        return {"surface": row.surface.name, "flow": None, "node": None}
    node = (
        row.inline_surface.task_node
        if isinstance(row, InlineSurfacePythonTool)
        else row.agent_inline_surface.agent_node
    )
    return {"surface": None, "flow": node.graph.name, "node": node.node_name}
