from __future__ import annotations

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
    def find_broken_connections(tool, new_variables: object, org_id: int) -> list[dict]:
        """Return the tool's connections in `org_id` that `new_variables` would break.

        A connection breaks when the new variables make a user_input required that the
        tool did not require before, and the connection's settings do not set it. A
        denied tool has no connection, so its rows never break.

        Each entry names where the connection is: `surface` for a shared or owned
        surface, `flow` and `node` for a node's own surface, plus the `connection`
        name the agent sees and the `missing_settings`.

        `new_variables` is the request's value, unchecked in shape, so it is read like a
        stored one: a value that is not a list counts as no variables.

        Only connections in `org_id` are listed. The result goes back to the caller, so
        a connection in another org is never named, even when the same tool breaks it.
        The view passes the caller's active org; this service never resolves one itself.
        """
        newly_required = required_user_inputs(
            normalize_tool_variables(new_variables)
        ) - required_user_inputs(tool.declared_variables)
        if not newly_required:
            return []

        broken = []
        rows = [
            *SurfacePythonTool.objects.filter(
                python_tool=tool, mode=ToolMode.ALLOW, surface__org_id=org_id
            )
            .select_related("surface")
            .order_by("pk"),
            *InlineSurfacePythonTool.objects.filter(
                python_tool=tool,
                mode=ToolMode.ALLOW,
                inline_surface__task_node__graph__org_id=org_id,
            )
            .select_related("inline_surface__task_node__graph")
            .order_by("pk"),
            *AgentInlineSurfacePythonTool.objects.filter(
                python_tool=tool,
                mode=ToolMode.ALLOW,
                agent_inline_surface__agent_node__graph__org_id=org_id,
            )
            .select_related("agent_inline_surface__agent_node__graph")
            .order_by("pk"),
        ]
        for row in rows:
            missing = sorted(
                name for name in newly_required if row.settings.get(name) in (None, "")
            )
            if missing:
                broken.append(
                    {
                        **_location(row),
                        "connection": row.name or tool.name,
                        "missing_settings": missing,
                    }
                )
        return broken


def _location(row) -> dict:
    if isinstance(row, SurfacePythonTool):
        return {"surface": row.surface.name, "flow": None, "node": None}
    node = (
        row.inline_surface.task_node
        if isinstance(row, InlineSurfacePythonTool)
        else row.agent_inline_surface.agent_node
    )
    return {"surface": None, "flow": node.graph.name, "node": node.node_name}
