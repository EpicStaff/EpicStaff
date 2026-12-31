"""Aggregates per-tool usage counts (surfaces) for the Tools page, plus the
per-tool reference DETAIL lookup for the "Where is this used?" modal.

Reports a single thing — surfaces attaching the tool — split into three
separate buckets, purely from which through-model family the row comes from
(no runtime-reachability semantics implied):

- `agent_surface` — a catalog `Surface` (via `SurfacePythonTool`/
  `SurfaceMcpTool`) whose `owner_agent` is set.
- `shared_surface` — a catalog `Surface` whose `owner_agent` is null.
- `inline_surface` — an `InlineSurface` on a `TaskNode` (via
  `InlineSurfacePythonTool`/`InlineSurfaceMcpTool`) or an `AgentInlineSurface`
  on an `AgentNode` (via `AgentInlineSurfacePythonTool`/
  `AgentInlineSurfaceMcpTool`) — both collapse into this one bucket.

Only tools the caller may View are answered. An entry of an agent or a flow the
caller cannot view shows that agent's or flow's name and nothing more: one entry per
such agent or flow, without an id or a node, and the counts are the entries shown.

`mode="deny"` rows never count as usage — a deny row exists to *suppress* a
tool, so counting it would invert its meaning.

Deliberately query-shaped as a small, fixed number of bulk queries + Python
list merging (rather than annotate()-ing multiple Count(distinct=True)
aggregates in one query, which silently multiplies rows across independent
reverse joins) and rather than a per-tool query loop.

Split per tool kind (python-code-tool / mcp-tool) rather than dispatched
through a shared `unique_name` prefix — each kind has its own usage/
usage-detail actions on its own ViewSet, scoped to plain numeric ids instead
of `<prefix>:<id>` strings.
"""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from agents.models import (
    AgentInlineSurfaceMcpTool,
    AgentInlineSurfacePythonTool,
    InlineSurfaceMcpTool,
    InlineSurfacePythonTool,
    SurfaceMcpTool,
    SurfacePythonTool,
    ToolMode,
)
from django.db.models import Count, Exists, OuterRef, Q, QuerySet
from rbac.access.entity_permissions.registry import kind_for, kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver, _shown_reference
from rbac.models.enums import Permission, ResourceType
from tools.models import McpTool, PythonCodeTool

_AGENT = kind_for("agent")
_FLOW = kind_for("flow")


@dataclass(frozen=True)
class _ToolKindConfig:
    """One registry entry per tool kind, bundling everything the dispatch
    functions below need. A third tool kind is a single new entry here
    instead of coordinated edits across separate model/field dicts and an
    `if/elif` chain."""

    catalog_model: type
    task_inline_model: type
    agent_inline_model: type
    tool_field: str
    usage_fn: Callable[[int, QuerySet, EntityPermissionResolver], list[dict]]


@dataclass(frozen=True)
class _Entry:
    """One usage entry, with the agent or flow whose View decides how much of it is shown.

    `holder_id` is None for a shared surface, which belongs to neither and is always shown.
    """

    shown: dict
    holder_id: int | None
    holder_name: str | None


class _EntriesShown:
    """The entries of one bucket of one tool, as the caller sees them.

    An entry of an agent or flow the caller may view stays whole. Of one the caller
    cannot view only the name is shown, once: no id, no node, no surface name, and
    not how many entries it holds.
    """

    def __init__(self):
        self.entries: list[dict] = []
        self._named_holder_ids: set[int] = set()

    def add(self, entry: _Entry, *, holder_is_viewable: bool) -> None:
        if entry.holder_id is None or holder_is_viewable:
            self.entries.append(entry.shown)
        elif entry.holder_id not in self._named_holder_ids:
            self._named_holder_ids.add(entry.holder_id)
            self.entries.append(
                {
                    **_shown_reference(entry.holder_id, entry.holder_name, viewable=False),
                    "node_id": None,
                }
            )


class ToolNotFoundError(Exception):
    """Raised by `get_python_code_tool_usage_detail`/`get_mcp_tool_usage_detail`
    when the given tool id doesn't exist, isn't visible to `org_id` or the caller
    cannot View it."""


def get_tools_usage(
    org_id: int,
    tool_class: type,
    ids: set[int] | None = None,
    *,
    entity_permissions: EntityPermissionResolver,
) -> list[dict]:
    """Usage counts of the tools of `tool_class` the caller may View: all of them, or those among `ids`."""
    config = _TOOL_KIND_REGISTRY.get(tool_class)
    if config is None:
        raise ValueError(f"Unsupported tool_class: {tool_class}")

    viewable = entity_permissions.accessible(kind_for_model(tool_class))
    if ids:
        viewable = viewable.filter(id__in=ids)
    return config.usage_fn(org_id, viewable, entity_permissions)


def _get_python_code_tool_usage(
    org_id: int, viewable: QuerySet, entity_permissions: EntityPermissionResolver
) -> list[dict]:
    tool_built_in = dict(viewable.values_list("id", "built_in"))
    return _get_tool_usage(org_id, tool_built_in, PythonCodeTool, entity_permissions)


def _get_mcp_tool_usage(
    org_id: int, viewable: QuerySet, entity_permissions: EntityPermissionResolver
) -> list[dict]:
    tool_built_in = dict.fromkeys(viewable.values_list("id", flat=True), False)
    return _get_tool_usage(org_id, tool_built_in, McpTool, entity_permissions)


_TOOL_KIND_REGISTRY: dict[type, _ToolKindConfig] = {
    PythonCodeTool: _ToolKindConfig(
        catalog_model=SurfacePythonTool,
        task_inline_model=InlineSurfacePythonTool,
        agent_inline_model=AgentInlineSurfacePythonTool,
        tool_field="python_tool_id",
        usage_fn=_get_python_code_tool_usage,
    ),
    McpTool: _ToolKindConfig(
        catalog_model=SurfaceMcpTool,
        task_inline_model=InlineSurfaceMcpTool,
        agent_inline_model=AgentInlineSurfaceMcpTool,
        tool_field="mcp_tool_id",
        usage_fn=_get_mcp_tool_usage,
    ),
}


def _get_tool_usage(
    org_id: int,
    tool_built_in: dict[int, bool],
    tool_class: type,
    entity_permissions: EntityPermissionResolver,
) -> list[dict]:
    """Shared aggregation body for `_get_python_code_tool_usage`/
    `_get_mcp_tool_usage`: given the per-kind `{tool_id: is_built_in}` map
    (already scoped/filtered by the caller), builds the usage rows."""
    tool_ids = list(tool_built_in.keys())

    surfaces_by_tool = _surfaces_by_tool(org_id, tool_ids, tool_class, entity_permissions)

    return _build_rows(
        tool_ids,
        surfaces_by_tool,
        is_built_in=lambda tool_id: tool_built_in.get(tool_id, False),
    )


def _empty_buckets() -> dict[str, list[dict]]:
    return {"agent_surface": [], "shared_surface": [], "inline_surface": []}


def _surfaces_by_tool(
    org_id: int,
    tool_ids: list[int],
    tool_class: type,
    entity_permissions: EntityPermissionResolver,
) -> dict[int, dict[str, list[dict]]]:
    """Per-tool-id `{"agent_surface": [...], "shared_surface": [...],
    "inline_surface": [...]}` buckets across the three attachment families. Each
    `mode="allow"` row is reported as its own entry; entries are
    intentionally NOT deduped (e.g. two different flow nodes both attaching
    the same tool inline produce two separate `inline_surface` entries). Still ONE
    bulk query per through-model family — the catalog-surface query is fetched
    once and split into `agent_surface`/`shared_surface` in Python based on
    `owner_agent_id`; the two inline families both feed the single `inline_surface`
    bucket. One more query per kind, agents and flows, tells which of them the caller
    may view; an entry of one it cannot view becomes its name alone (`_EntriesShown`).
    Without surfaces READ (`_sees_surfaces`) the caller is shown no surface: no entry,
    no query."""
    if not _sees_surfaces(entity_permissions):
        return {}
    catalog = list(_catalog_surface_entries(org_id, tool_ids, tool_class))
    inline = [
        *_task_inline_surface_entries(org_id, tool_ids, tool_class),
        *_agent_inline_surface_entries(org_id, tool_ids, tool_class),
    ]
    viewable_agent_ids = entity_permissions._viewable_ids(
        _AGENT, [entry.holder_id for _, _, entry in catalog]
    )
    viewable_flow_ids = entity_permissions._viewable_ids(
        _FLOW, [entry.holder_id for _, entry in inline]
    )

    shown: dict[int, dict[str, _EntriesShown]] = defaultdict(
        lambda: {bucket: _EntriesShown() for bucket in _empty_buckets()}
    )
    for tool_id, bucket, entry in catalog:
        shown[tool_id][bucket].add(entry, holder_is_viewable=entry.holder_id in viewable_agent_ids)
    for tool_id, entry in inline:
        shown[tool_id]["inline_surface"].add(
            entry, holder_is_viewable=entry.holder_id in viewable_flow_ids
        )

    return {
        tool_id: {bucket: entries.entries for bucket, entries in buckets.items()}
        for tool_id, buckets in shown.items()
    }


def _sees_surfaces(entity_permissions: EntityPermissionResolver) -> bool:
    """Whether the caller may see surfaces at all (surfaces READ): usage is told only through them. No query."""
    return entity_permissions.passes_resource_type_gate(ResourceType.SURFACES, Permission.READ)


def _catalog_surface_links(org_id: int, tool_class: type) -> QuerySet:
    """The catalog-surface rows of `org_id` that count as using a tool of `tool_class`."""
    return _TOOL_KIND_REGISTRY[tool_class].catalog_model.objects.filter(
        mode=ToolMode.ALLOW, surface__org_id=org_id
    )


def _task_inline_surface_links(org_id: int, tool_class: type) -> QuerySet:
    """The task-node inline-surface rows of `org_id` that count as using a tool of `tool_class`."""
    return _TOOL_KIND_REGISTRY[tool_class].task_inline_model.objects.filter(
        mode=ToolMode.ALLOW, inline_surface__task_node__graph__org_id=org_id
    )


def _agent_inline_surface_links(org_id: int, tool_class: type) -> QuerySet:
    """The agent-node inline-surface rows of `org_id` that count as using a tool of `tool_class`."""
    return _TOOL_KIND_REGISTRY[tool_class].agent_inline_model.objects.filter(
        mode=ToolMode.ALLOW, agent_inline_surface__agent_node__graph__org_id=org_id
    )


def _viewable_links(
    org_id: int, tool_class: type, entity_permissions: EntityPermissionResolver
) -> tuple[QuerySet, QuerySet, QuerySet]:
    """The catalog, task-inline and agent-inline links of `org_id` the caller may see.

    Without surfaces READ (`_sees_surfaces`) the caller sees no surface, so no link:
    every tool reads as unused. A link of an agent or a flow the caller cannot view is
    left out whole, so a count built on these says nothing about what the caller cannot
    see. A shared surface belongs to neither and counts. Each holder is asked by id in a
    subquery: no query of its own.
    """
    if not _sees_surfaces(entity_permissions):
        return tuple(
            links(org_id, tool_class).none()
            for links in (
                _catalog_surface_links,
                _task_inline_surface_links,
                _agent_inline_surface_links,
            )
        )
    viewable_agents = entity_permissions.accessible(_AGENT)
    viewable_flows = entity_permissions.accessible(_FLOW)

    def of_viewable_flow(graph_path: str) -> Exists:
        return Exists(viewable_flows.filter(pk=OuterRef(graph_path)))

    return (
        _catalog_surface_links(org_id, tool_class).filter(
            Q(surface__owner_agent__isnull=True)
            | Exists(viewable_agents.filter(pk=OuterRef("surface__owner_agent_id")))
        ),
        _task_inline_surface_links(org_id, tool_class).filter(
            of_viewable_flow("inline_surface__task_node__graph_id")
        ),
        _agent_inline_surface_links(org_id, tool_class).filter(
            of_viewable_flow("agent_inline_surface__agent_node__graph_id")
        ),
    )


def usage_counts(
    org_id: int,
    tool_class: type,
    ids: list[int] | None = None,
    *,
    entity_permissions: EntityPermissionResolver,
) -> dict[int, dict[str, int]]:
    """Per-bucket usage counts of `tool_class` rows in `org_id`, keyed by tool id.

    Counts the links `get_tools_usage` shows whole, with one grouped query per link family
    rather than a subquery per tool, so it costs three queries for one tool or every tool.
    Only `org_id`'s surfaces count: a built-in tool used by another org reads 0. A link of
    an agent or a flow the caller cannot view never counts (`_viewable_links`).

    Args:
        ids: Tools to count; `None` counts every tool `org_id` uses.

    Returns:
        `{tool_id: {"agent_surface", "shared_surface", "inline_surface"}}`; a tool with
        no usage is absent.
    """
    tool_field = _TOOL_KIND_REGISTRY[tool_class].tool_field
    id_filter = {} if ids is None else {f"{tool_field}__in": ids}
    counts: dict[int, dict[str, int]] = defaultdict(_zero_counts)
    catalog_links, *inline_links = _viewable_links(org_id, tool_class, entity_permissions)

    catalog = (
        catalog_links.filter(**id_filter)
        .order_by()
        .values(tool_field)
        .annotate(
            agent_surface=Count("pk", filter=Q(surface__owner_agent__isnull=False)),
            shared_surface=Count("pk", filter=Q(surface__owner_agent__isnull=True)),
        )
        .values_list(tool_field, "agent_surface", "shared_surface")
    )
    for tool_id, agent_surface, shared_surface in catalog:
        counts[tool_id]["agent_surface"] = agent_surface
        counts[tool_id]["shared_surface"] = shared_surface
    for links in inline_links:
        inline = (
            links.filter(**id_filter)
            .order_by()
            .values(tool_field)
            .annotate(link_count=Count("pk"))
            .values_list(tool_field, "link_count")
        )
        for tool_id, link_count in inline:
            counts[tool_id]["inline_surface"] += link_count
    return dict(counts)


def _zero_counts() -> dict[str, int]:
    return {"agent_surface": 0, "shared_surface": 0, "inline_surface": 0}


def usage_conditions(
    org_id: int, tool_class: type, *, entity_permissions: EntityPermissionResolver
) -> dict[str, Q]:
    """Per bucket, "the `tool_class` row has a usage in it" as a filter condition, plus `"any"`.

    Each is `pk IN (<the org's links>)`: not correlated to the row, so the database reads
    the links once for all rows rather than once per tool. Only the links `usage_counts`
    counts are read, so a filter agrees with the counts shown.

    Returns:
        `{"agent_surface", "shared_surface", "inline_surface", "any"}` to `Q` conditions.
    """
    tool_field = _TOOL_KIND_REGISTRY[tool_class].tool_field
    catalog_links, task_inline_links, agent_inline_links = _viewable_links(
        org_id, tool_class, entity_permissions
    )

    def has(links: QuerySet) -> Q:
        return Q(pk__in=links.values(tool_field))

    inline = has(task_inline_links) | has(agent_inline_links)
    return {
        "agent_surface": has(catalog_links.filter(surface__owner_agent__isnull=False)),
        "shared_surface": has(catalog_links.filter(surface__owner_agent__isnull=True)),
        "inline_surface": inline,
        # One catalog probe for both catalog buckets.
        "any": has(catalog_links) | inline,
    }


def _catalog_surface_entries(org_id: int, tool_ids: list[int], tool_class: type):
    """Yields `(tool_id, bucket, entry)` for catalog-surface rows — one bulk
    query, split by `owner_agent_id` into the `agent_surface`/`shared_surface`
    buckets in Python."""
    tool_field = _TOOL_KIND_REGISTRY[tool_class].tool_field

    rows = (
        _catalog_surface_links(org_id, tool_class)
        .filter(**{f"{tool_field}__in": tool_ids})
        .values_list(
            tool_field,
            "surface_id",
            "surface__name",
            "surface__owner_agent_id",
            "surface__owner_agent__name",
        )
    )

    for tool_id, surface_id, surface_name, owner_agent_id, owner_agent_name in rows:
        bucket = "agent_surface" if owner_agent_id is not None else "shared_surface"
        shown = {"id": surface_id, "name": surface_name, "node_id": None}
        yield tool_id, bucket, _Entry(shown, owner_agent_id, owner_agent_name)


def _task_inline_surface_entries(org_id: int, tool_ids: list[int], tool_class: type):
    """Yields `(tool_id, entry)` for task-node inline-surface rows."""
    tool_field = _TOOL_KIND_REGISTRY[tool_class].tool_field

    rows = (
        _task_inline_surface_links(org_id, tool_class)
        .filter(**{f"{tool_field}__in": tool_ids})
        .values_list(
            tool_field,
            "inline_surface__task_node__graph_id",
            "inline_surface__task_node__graph__name",
            "inline_surface__task_node__node_name",
            "inline_surface__task_node_id",
        )
    )

    for tool_id, graph_id, graph_name, node_name, node_id in rows:
        yield tool_id, _inline_entry(graph_id, graph_name, node_name, node_id)


def _agent_inline_surface_entries(org_id: int, tool_ids: list[int], tool_class: type):
    """Yields `(tool_id, entry)` for agent-node inline-surface rows."""
    tool_field = _TOOL_KIND_REGISTRY[tool_class].tool_field

    rows = (
        _agent_inline_surface_links(org_id, tool_class)
        .filter(**{f"{tool_field}__in": tool_ids})
        .values_list(
            tool_field,
            "agent_inline_surface__agent_node__graph_id",
            "agent_inline_surface__agent_node__graph__name",
            "agent_inline_surface__agent_node__node_name",
            "agent_inline_surface__agent_node_id",
        )
    )

    for tool_id, graph_id, graph_name, node_name, node_id in rows:
        yield tool_id, _inline_entry(graph_id, graph_name, node_name, node_id)


def _inline_entry(graph_id: int, graph_name: str, node_name: str, node_id: int) -> _Entry:
    shown = {"id": graph_id, "name": f"{graph_name} - {node_name}", "node_id": node_id}
    return _Entry(shown, graph_id, graph_name)


def get_python_code_tool_usage_detail(
    tool_id: int, org_id: int, entity_permissions: EntityPermissionResolver
) -> dict:
    """Return the "Where is this used?" detail for a single `PythonCodeTool`:
    `{"agent_surface": [{"id", "name"}, ...], "shared_surface": [...],
    "inline_surface": [...]}`. Raises `ToolNotFoundError` if the tool doesn't exist,
    isn't visible to `org_id` or the caller cannot View it.
    """
    return _get_tool_usage_detail(
        tool_id,
        org_id,
        entity_permissions,
        tool_class=PythonCodeTool,
        not_found_message=f"python-code-tool:{tool_id} not found",
    )


def get_mcp_tool_usage_detail(
    tool_id: int, org_id: int, entity_permissions: EntityPermissionResolver
) -> dict:
    """MCP-tool counterpart of `get_python_code_tool_usage_detail`. See its
    docstring for the three-bucket shape (unchanged for MCP tools).
    """
    return _get_tool_usage_detail(
        tool_id,
        org_id,
        entity_permissions,
        tool_class=McpTool,
        not_found_message=f"mcp-tool:{tool_id} not found",
    )


def _get_tool_usage_detail(
    tool_id: int,
    org_id: int,
    entity_permissions: EntityPermissionResolver,
    tool_class: type,
    not_found_message: str,
) -> dict:
    """Shared body for `get_python_code_tool_usage_detail`/
    `get_mcp_tool_usage_detail`: existence check + surface lookup.

    A tool exists for the caller when the caller may View it: the same rows
    `get_tools_usage` answers (the kind's organization scope, shared built-ins
    included, then the caller's per-item rules), so a tool in the usage list is
    never a 404 here."""
    viewable = entity_permissions.accessible(kind_for_model(tool_class))
    if not viewable.filter(id=tool_id).exists():
        raise ToolNotFoundError(not_found_message)

    return _surfaces_by_tool(org_id, [tool_id], tool_class, entity_permissions).get(
        tool_id, _empty_buckets()
    )


def _build_rows(
    tool_ids: list[int],
    surfaces_by_tool: dict[int, dict[str, list[dict]]],
    is_built_in,
) -> list[dict]:
    rows: list[dict] = []
    for tool_id in tool_ids:
        buckets = surfaces_by_tool.get(tool_id, _empty_buckets())
        rows.append(
            {
                "id": tool_id,
                "agent_surface_count": len(buckets["agent_surface"]),
                "shared_surface_count": len(buckets["shared_surface"]),
                "inline_surface_count": len(buckets["inline_surface"]),
                "is_built_in": bool(is_built_in(tool_id)),
            }
        )
    return rows
