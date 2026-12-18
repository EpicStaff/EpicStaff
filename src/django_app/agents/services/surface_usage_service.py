from __future__ import annotations

from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver, _shown_reference
from tables.models.graph_models import AgentNode, TaskNode

from agents.models.agent_models import AgentDefaultSurface, SurfacePlace
from agents.models.surface_models import Surface

NODE_TYPE_TASK = "task"
NODE_TYPE_AGENT = "agent"

_AGENT = kind_for("agent")
_FLOW = kind_for("flow")


class SurfaceUsageService:
    """Answers "where is this surface used?" for one surface of one organization."""

    @classmethod
    def usage(cls, *, surface: Surface, entity_permissions: EntityPermissionResolver) -> dict:
        """Agents defaulting to the surface and flow nodes referencing it directly.

        Flow usage is direct only: the runtime attaches a surface to a node from
        the node's own `surface_list`, never from the agent's default surfaces.
        The name of every agent and flow is shown. Of an agent or flow the caller
        cannot view, the name is all that is shown: no id, no place, no nodes, and an
        agent the caller cannot view is listed once, whatever places it holds. The
        counters `hidden_agent_count` and `hidden_flow_count` are always 0.
        Soft-deleted agents, default-surface rows, nodes and graphs are skipped.

        Args:
            surface: Surface already resolved inside the caller's organization.
            entity_permissions: What the caller may do on single items of that organization.
        """
        agent_rows = cls._agent_rows(surface)
        nodes = cls._nodes(surface)
        viewable_agent_ids = entity_permissions._viewable_ids(
            _AGENT,
            [row["id"] for row in agent_rows] + [node["agent_definition_id"] for node in nodes],
        )
        viewable_flow_ids = entity_permissions._viewable_ids(
            _FLOW, [node["graph_id"] for node in nodes]
        )
        return {
            "agents": cls._agents(agent_rows, viewable_agent_ids),
            "flows": cls._flows(nodes, viewable_flow_ids, viewable_agent_ids),
            "hidden_agent_count": 0,
            "hidden_flow_count": 0,
        }

    @staticmethod
    def _agent_rows(surface: Surface) -> list[dict]:
        """One row per (agent, place), including the owner's implicit "all" row."""
        rows = [
            {
                "id": row["agent_definition_id"],
                "name": row["agent_definition__name"],
                "place": row["place"],
            }
            for row in AgentDefaultSurface.objects.filter(
                surface=surface,
                agent_definition__active=True,
                agent_definition__org_id=surface.org_id,
            ).values("agent_definition_id", "agent_definition__name", "place")
        ]

        # Mirrors AgentDefinitionSurfaceService.get_default_surfaces: an owner without
        # an explicit row for its own surface still applies it in every place.
        owner = surface.owner_agent
        if (
            owner is not None
            and owner.active
            and owner.org_id == surface.org_id
            and not any(row["id"] == owner.pk for row in rows)
        ):
            rows.append({"id": owner.pk, "name": owner.name, "place": SurfacePlace.ALL.value})
        return rows

    @staticmethod
    def _agents(agent_rows: list[dict], viewable_agent_ids: set[int]) -> list[dict]:
        shown = [row for row in agent_rows if row["id"] in viewable_agent_ids]
        # One name-only row per agent the caller cannot view.
        names_only = {
            row["id"]: {**_shown_reference(row["id"], row["name"], viewable=False), "place": None}
            for row in agent_rows
            if row["id"] not in viewable_agent_ids
        }
        return sorted(
            [*shown, *names_only.values()],
            key=lambda row: (row["name"], row["place"] or "", row["id"] or 0),
        )

    @staticmethod
    def _nodes(surface: Surface) -> list[dict]:
        """The task and agent nodes of live flows that attach the surface, with their node type."""
        nodes = []
        for node_type, model in ((NODE_TYPE_TASK, TaskNode), (NODE_TYPE_AGENT, AgentNode)):
            nodes.extend(
                {**node, "node_type": node_type}
                for node in model.objects.filter(
                    surface_list=surface,
                    graph__active=True,
                    graph__org_id=surface.org_id,
                ).values(
                    "id",
                    "node_name",
                    "graph_id",
                    "graph__name",
                    "agent_definition_id",
                    "agent_definition__name",
                    "agent_definition__active",
                )
            )
        return nodes

    @staticmethod
    def _flows(
        nodes: list[dict], viewable_flow_ids: set[int], viewable_agent_ids: set[int]
    ) -> list[dict]:
        flows: dict[int, dict] = {}
        for node in nodes:
            is_viewable = node["graph_id"] in viewable_flow_ids
            flow = flows.setdefault(
                node["graph_id"],
                {
                    **_shown_reference(node["graph_id"], node["graph__name"], viewable=is_viewable),
                    "nodes": [],
                },
            )
            if not is_viewable:
                # The name of the flow, and nothing of what is in it.
                continue
            # A soft-deleted agent is shown as no agent, like a node without one.
            has_agent = node["agent_definition_id"] is not None and node["agent_definition__active"]
            flow["nodes"].append(
                {
                    "id": node["id"],
                    "node_name": node["node_name"],
                    "node_type": node["node_type"],
                    "agent_id": (
                        node["agent_definition_id"]
                        if node["agent_definition_id"] in viewable_agent_ids
                        else None
                    ),
                    "agent_name": node["agent_definition__name"] if has_agent else None,
                }
            )

        for flow in flows.values():
            flow["nodes"].sort(key=lambda node: (node["node_name"], node["id"]))
        return sorted(flows.values(), key=lambda flow: (flow["name"], flow["id"] or 0))
