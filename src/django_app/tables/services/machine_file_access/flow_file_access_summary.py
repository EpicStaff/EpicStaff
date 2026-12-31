"""What the flow editor cannot know itself about a saved flow's file access, for one reader."""

from collections import defaultdict
from collections.abc import Iterable, Mapping

from django.db.models import Model
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from src.shared.models.storage_scope import StorageAction
from tables.models import Graph
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.file_access_entries import entry_path
from tables.services.machine_file_access.file_access_resolution import (
    ResolvedAccess,
    StorageLimit,
    allowed_above,
    allowed_actions,
    allowed_at,
    allowed_at_or_inside,
    covers,
    differs_at_or_inside,
    enforced,
    resolve_list,
    storage_limits,
)
from tables.services.machine_file_access.flow_files import (
    NODE_FILE_ACCESS_SLOTS,
    FlowFilesOfRun,
    flow_file_actions,
)
from tables.services.machine_file_access.flow_node_file_access import (
    FlowNodeFileAccess,
    NodeKey,
    action_codes,
    agent_definition_id,
    node_key,
    node_reference,
    ordered_node_references,
)
from tables.services.machine_file_access.node_lock import NodeFileAccessLock
from tables.services.machine_file_access.rows import _INLINE_SURFACE_ROWS
from tables.services.machine_file_access.stored_rows import StoredSurfaceRowsOfNodes


class FlowFileAccessSummary:
    """The file access of a saved flow as one reader may be told of it.

    Per row of the flow's Flow files: the actions the reader holds on it (a folder: on the
    folder and everything inside it), and the nodes using it. Per node with file access:
    whether the node lock holds it for the reader, and for an agent or task node, per file
    or folder its surfaces ask for, what they ask and what the flow gives of it. Access
    notes: per node, what storage cannot give as the rows resolve (`storage_limits`).

    What a node gets is computed on everything, as its run gets it: all its surfaces and
    every row of the flow. Nothing tells where a file or a surface the reader may not see
    lies:

    - A file the reader cannot view is told by its name only, with no action held. Its
      row is used only by the nodes that picked it (a pick carries no path); no surface
      request or access note is told on it.
    - A surface the reader may not see (none without surfaces READ, nor one whose owner
      agent they cannot view) asks for nothing here, and neither does a surface row of a
      file they cannot view.
    - Where rows or surfaces the reader cannot see change what a request is given, on the
      requested path or inside it, the request is `affected_by_hidden`.
    - An access note is told only when the node read as the reader is shown it hits the
      same limit on the same path, so no note comes from hidden rows or surfaces alone.
    - An access note links the node's agent only when the reader may view that agent.

    A constant number of queries, whatever the number of nodes and rows: the rows once,
    the nodes once per node model, the picks once per pick field, the surfaces and their
    rows once (shared with the node lock), which surfaces the reader may see, the
    reader's view of the files once, which agents of noted nodes they may view, and the
    ceiling's queries for the rows and the lock.

    Args:
        resolver: The reader's actions in the flow's organization.
    """

    def __init__(self, graph: Graph, resolver: EntityPermissionResolver):
        self._graph = graph
        self._resolver = resolver
        self._ceiling = MachineFileAccessCeiling(resolver)
        self._flow_files = FlowFilesOfRun(graph.pk)
        self._surface_rows = StoredSurfaceRowsOfNodes()

    def build(self) -> dict:
        """Return `{"storage_file_permissions", "nodes", "access_notes"}` (the endpoint's body)."""
        access = FlowNodeFileAccess(
            self._graph, self._resolver, self._flow_files, self._surface_rows
        )
        nodes = access.nodes
        lock = NodeFileAccessLock(self._ceiling, self._flow_files, self._surface_rows)
        for node in nodes:
            lock.expect(node)
        picked_file_ids = {
            node_key(node): [
                file_id
                for slot in NODE_FILE_ACCESS_SLOTS.get(type(node), ())
                for file_id in self._flow_files.picked_file_ids(node, slot)
            ]
            for node in nodes
        }
        machines = {
            node_key(node): access.machines(node, self._flow_files.access) for node in nodes
        }
        shown_flow = resolve_list(access.shown_rows(self._flow_files.rows))
        requests_by_node = {
            node_key(node): requests
            for node in nodes
            if type(node) in _INLINE_SURFACE_ROWS
            and (
                requests := _surface_file_requests(
                    access, node, machines[node_key(node)], shown_flow
                )
            )
        }
        rows = self._flow_files.columns_by_file_id
        viewable_rows = {
            file_id: columns
            for file_id, columns in rows.items()
            if access.files_by_id[file_id].file_id is not None
        }
        held = self._ceiling.flags_held_on(
            {path: item_type for path, item_type, _ in viewable_rows.values()}
        )

        node_references = {node_key(node): node_reference(node) for node in nodes}
        used_by: dict[int, list[NodeKey]] = defaultdict(list)
        for key, file_ids in picked_file_ids.items():
            for file_id in dict.fromkeys(file_ids):
                used_by[file_id].append(key)
        # An agent or task node uses a row through a request that overlaps it: told only on
        # rows the reader can view, as a path compared with a hidden one would locate it.
        for key, requests in requests_by_node.items():
            for file_id, (path, item_type, _) in viewable_rows.items():
                row_path = entry_path(path, item_type)
                if any(
                    _overlap(request["reference_names"]["storage_file"], row_path)
                    for request in requests
                ):
                    used_by[file_id].append(key)

        storage_file_permissions = []
        for file_id, (path, item_type, permissions) in rows.items():
            shown = access.files_by_id[file_id]
            held_flags = held.get(path, frozenset()) if file_id in viewable_rows else frozenset()
            storage_file_permissions.append(
                {
                    "storage_file": shown.file_id,
                    "reference_names": {
                        "storage_file": (
                            entry_path(path, item_type)
                            if file_id in viewable_rows
                            else shown.reference_name
                        )
                    },
                    "actions": flow_file_actions(permissions),
                    "entity_actions_allowed": action_codes(
                        flag.storage_action
                        for flag in FILE_ACCESS_FLAGS
                        if flag.field_name in held_flags
                    ),
                    "used_by": ordered_node_references(
                        node_references[key] for key in used_by[file_id]
                    ),
                }
            )
        storage_file_permissions.sort(
            key=lambda row: (row["reference_names"]["storage_file"] or "", row["storage_file"] or 0)
        )

        summary_nodes = []
        for node in nodes:
            key = node_key(node)
            requests = requests_by_node.get(key, [])
            is_locked = lock.is_locked(node)
            if picked_file_ids[key] or requests or is_locked:
                summary_nodes.append(
                    {
                        **node_references[key],
                        "is_file_access_locked": is_locked,
                        "surface_file_requests": requests,
                    }
                )
        return {
            "storage_file_permissions": storage_file_permissions,
            "nodes": ordered_node_references(summary_nodes),
            "access_notes": self._access_notes(access, machines, shown_flow),
        }

    def _access_notes(
        self,
        access: FlowNodeFileAccess,
        machines: Mapping[NodeKey, list[ResolvedAccess]],
        shown_flow: ResolvedAccess,
    ) -> list[dict]:
        """Per node, what storage cannot give of what it gets, as the reader may be told of it.

        A limit is told only when the same machine read as the reader is shown it (the
        surfaces they are shown, the rows they can view) hits the same limit on the same
        path: a limit only hidden rows or surfaces make is not told, so a note never
        locates them. The agent's id is told only when the reader may view the agent: one
        query for every noted node; no note, no query.
        """
        limits_by_node = {
            node_key(node): list(
                dict.fromkeys(
                    limit
                    for machine, shown_machine in zip(
                        machines[node_key(node)],
                        access.machines(node, shown_flow, shown=True),
                        strict=True,
                    )
                    for limit in _told_limits(machine, shown_machine)
                    if access.viewable(limit.path)
                )
            )
            for node in access.nodes
        }
        noted = [node for node in access.nodes if limits_by_node[node_key(node)]]
        viewable_agent_ids = self._resolver._viewable_ids(
            kind_for("agent"), (agent_definition_id(node) for node in noted)
        )
        return ordered_node_references(
            {
                **node_reference(node),
                "storage_file": access.file_id(limit.path),
                "reference_names": {"storage_file": limit.path},
                "action": action_codes([limit.action])[0],
                "kind": limit.kind,
                "agent_definition_id": (
                    agent_id
                    if (agent_id := agent_definition_id(node)) in viewable_agent_ids
                    else None
                ),
            }
            for node in noted
            for limit in limits_by_node[node_key(node)]
        )


def _surface_file_requests(
    access: FlowNodeFileAccess,
    node: Model,
    machines: list[ResolvedAccess],
    shown_flow: ResolvedAccess,
) -> list[dict]:
    """An agent or task node's `surface_file_requests`: what its shown surfaces ask, and what it is given.

    What is asked is read from the surfaces the reader is shown, by the rows of files
    they can view, resolved and merged. Each asked path (`_asked`) is a request, given
    what the node gets on the path or inside it; so is each path inside one that closes
    what the folder around it gives (`_narrowed_inside`), given what the node gets on that
    path alone. What the node gets is read as its run's credential gives it (`enforced`),
    computed on every surface and every row of the flow. A request is `affected_by_hidden`
    when the same computed on the shown surfaces and the rows the reader can view differs
    where its `given_actions` are read: on an asked path, on it or inside it; on a path
    inside, on that path alone.
    """
    shown_surfaces = access.surfaces(node, shown=True)
    asked = _asked(shown_surfaces)
    if not asked:
        return []
    (machine,) = machines
    given = enforced(machine)
    (shown_machine,) = access.machines(node, shown_flow, shown=True)
    shown = enforced(shown_machine)
    requests = [
        (
            path,
            requested,
            requested & allowed_at_or_inside(given, path),
            differs_at_or_inside(given, shown, path, requested, allowed_only=True),
        )
        for path, requested in asked
    ]
    requests.extend(
        (
            path,
            requested,
            requested & allowed_at(given, path),
            bool((allowed_at(given, path) ^ allowed_at(shown, path)) & requested),
        )
        for path, requested in _narrowed_inside(shown_surfaces, shown, shown_flow, asked)
    )
    return [
        {
            "storage_file": access.file_id(path),
            "reference_names": {"storage_file": path},
            "requested_actions": action_codes(requested),
            "given_actions": action_codes(given_actions),
            "affected_by_hidden": affected_by_hidden,
        }
        for path, requested, given_actions, affected_by_hidden in sorted(
            requests, key=lambda request: request[0]
        )
    ]


def _asked(surfaces: ResolvedAccess) -> list[tuple[str, frozenset[StorageAction]]]:
    """Per path a row of the surfaces names, the actions they allow there, by path.

    A path covered by a broader one allowing at least the same actions adds nothing and is
    left out, as is a path allowing nothing (a row that only closes).
    """
    requested_by_path = {
        path: requested for path, item in surfaces.items() if (requested := allowed_actions(item))
    }
    return [
        (path, requested)
        for path, requested in sorted(requested_by_path.items())
        if not any(
            broader != path and covers(broader, path) and requested <= broader_requested
            for broader, broader_requested in requested_by_path.items()
        )
    ]


def _narrowed_inside(
    surfaces: ResolvedAccess,
    shown: ResolvedAccess,
    paths: Iterable[str],
    asked: list[tuple[str, frozenset[StorageAction]]],
) -> list[tuple[str, frozenset[StorageAction]]]:
    """Per path among `paths` inside an asked one where the node gets less than the surfaces ask, what they ask there.

    A path is told when, as the reader is shown it (`shown`), it closes a requested action
    the folder it lies in gives. It is decided on `shown` alone, so rows the reader cannot
    see never add or remove a path. A path that only opens more than the folder around
    it, or is asked itself, adds nothing.

    Args:
        surfaces: The shown surfaces, resolved and merged; what they ask on a path is read
            from its nearest row (List only on a folder).
        paths: Entry paths of the Flow files rows the reader can view: only a path with its
            own row can close what the folder around it gives.
    """
    asked_paths = [path for path, _ in asked]
    narrowed = []
    for path in sorted(set(paths) - set(asked_paths)):
        if not any(covers(asked_path, path) for asked_path in asked_paths):
            continue
        requested = allowed_at(surfaces, path)
        closes_given_above = requested & (allowed_above(shown, path) - allowed_at(shown, path))
        if closes_given_above:
            narrowed.append((path, requested))
    return narrowed


def _told_limits(machine: ResolvedAccess, shown_machine: ResolvedAccess) -> list[StorageLimit]:
    """The limits of `machine` that the reader's view of it (`shown_machine`) hits too, in order."""
    shown_limits = set(storage_limits(shown_machine))
    return [limit for limit in storage_limits(machine) if limit in shown_limits]


def _overlap(path: str, other: str) -> bool:
    """Whether one of two credential paths covers the other."""
    return covers(other, path) or covers(path, other)
