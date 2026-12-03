"""Turn flow attachments and node storage flags into machine file access lists.

Used by migration 0310 with the historical models it is given. Nothing here imports app
code, so later changes to the app cannot change what the migration does. After the
upgrade no machine may lose a file action it had (spec section 12); where an exact
conversion is hard, it gets more, and that is logged:

- Code node slot (python, webhook trigger, classification pre / post code): one row per
  file attached to its flow. Read gives list and view, write gives edit, delete gives
  delete. File Extractor and Audio nodes get list and view on every attachment. A flow
  without attachments gives nothing, as before.
- Task and agent nodes reached only the rows of their surfaces that lie inside the flow's
  attachments. Each row that lies wholly outside them gets a deny row (all four flags) in
  the node's own surface, which is created when missing. This reproduces the flow's cap
  and takes nothing the node had. A folder row broader than an attachment inside it gets
  none: a deny on the folder would also take the attached part, so the agent now reaches
  the whole folder in that flow (over-grant).
- A python tool with `use_storage` (allowed, and denied by none of the combined surfaces)
  ran with every action on the node's combined rows that allow something inside the
  flow's attachments. The node's own surface gets those files with every flag allowed;
  a deny anywhere in the combination still wins. Shared surfaces are never changed, so
  nothing spills to other nodes.
- In an agent's realtime chat such a tool ran with every action on the chat's combined
  rows. Those files go, every flag allowed, into one new surface owned by the agent and
  made its default for realtime only, so they reach that chat and nothing else.
- Stored flow versions get the same node lists, deny rows and storage-tool allows, from
  each snapshot node's flags, surfaces and own surface and the flow's attachments now. A
  snapshot without a readable list of nodes is left as it is, and so is each node of one
  that cannot be read (both logged); its other nodes are converted.

Binned flows, nodes and surfaces are converted like live ones, so a restore from the bin
gives back what they had; a row added to a binned own surface joins its recycle-bin batch.
A file in the recycle bin gets no row: a binned file is linked to nothing.

Not kept, by the owner's decision (each logged for the release notes): an explicit deny
in a storage tool's combination now applies to the tool (it used to have every action);
the run-wide storage account that gave every python tool every action on the paths of all
task and agent nodes of a run is closed; an attachment to a binned file gives nothing.

Re-runnable: rows are only added, raised from unset to allow, or (flow cap rows) set to
deny, and an own surface is created only when missing, so a second run changes nothing
and never fails on what the first one wrote.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import islice

from loguru import logger

ALLOW, DENY, UNSET = "allow", "deny", "unset"
FLAGS = ("can_list", "can_view", "can_edit", "can_delete")
_DENY_ALL = dict.fromkeys(FLAGS, DENY)
_EVERY_ACTION = dict.fromkeys(FLAGS, ALLOW)

# What each old node flag gave on the flow's attachments.
_FLAGS_OF_GRANT = {
    "read": ("can_list", "can_view"),
    "write": ("can_edit",),
    "delete": ("can_delete",),
}
# The prefix of a slot's flag columns; None for nodes that always viewed every attachment.
_VIEW_EVERY_ATTACHMENT = None

# (node model, its list field, the prefix of the slot's flag columns)
_CODE_SLOTS = (
    ("PythonNode", "storage_access_list", ""),
    ("WebhookTriggerNode", "storage_access_list", ""),
    ("ClassificationDecisionTableNode", "pre_storage_access_list", "pre_"),
    ("ClassificationDecisionTableNode", "post_storage_access_list", "post_"),
    ("FileExtractorNode", "storage_access_list", _VIEW_EVERY_ATTACHMENT),
    ("AudioTranscriptionNode", "storage_access_list", _VIEW_EVERY_ATTACHMENT),
)

BATCH_SIZE = 500
VERSIONS_PER_CHUNK = 200

# Snapshot keys, as flow versions store them.
_SNAPSHOT_FILE_KEY = "storage_file_id"
_SNAPSHOT_OWN_SURFACE_KEY = "inline_surface"
_SNAPSHOT_OWN_ROWS_KEY = "storage_items"

_INSIDE, _BROADER, _OUTSIDE = "inside", "broader", "outside"


def convert_attachments_and_flags(apps) -> None:
    """Give every machine, live, binned and in stored versions, the file access it had."""
    flows = _Flows.read(apps)
    storage_tool_ids = _storage_tool_ids(apps)
    _give_code_nodes_their_lists(apps, flows)
    _keep_what_storage_tools_reached_in_chats(apps, storage_tool_ids)
    for spec in _AGENT_NODE_MODELS:
        _keep_what_each_agent_node_reached(
            apps, _AgentNodes.read(apps, spec), flows, storage_tool_ids
        )
    _convert_versions(apps, flows, storage_tool_ids)
    _log_run_wide_account_closed(flows)


def _log_run_wide_account_closed(flows: "_Flows") -> None:
    """Name, per organization, the access the upgrade removes on purpose (owner decision).

    A run used to hand every python tool one storage account with every action on all paths
    of all task and agent nodes of the run. Nothing reproduces it: each machine now reaches
    only its own list.
    """
    for org_id in sorted({org_id for org_id in flows.org_ids.values() if org_id is not None}):
        logger.warning(
            "Machine file access: org={} the run-wide storage account (every action on the "
            "paths of every task and agent node of a run, handed to every python tool) is "
            "closed; each python tool now reaches only its own machine's files",
            org_id,
        )


# ---------------------------------------------------------------------------
# Flows and paths
# ---------------------------------------------------------------------------


@dataclass
class _Flows:
    """Each flow's organization and attachments, read once."""

    org_ids: dict[int, int | None] = field(default_factory=dict)
    attached_paths: dict[int, set[str]] = field(default_factory=lambda: defaultdict(set))
    live_file_ids: dict[int, list[int]] = field(default_factory=lambda: defaultdict(list))

    @classmethod
    def read(cls, apps) -> "_Flows":
        flows = cls()
        flows.org_ids = dict(
            apps.get_model("tables", "Graph").objects.values_list("pk", "org_id").iterator()
        )
        attachments = (
            apps.get_model("tables", "GraphStorageFile")
            .objects.order_by("pk")
            .values_list(
                "graph_id",
                "storage_file_id",
                "storage_file__path",
                "storage_file__item_type",
                "storage_file__active",
            )
        )
        for graph_id, file_id, path, item_type, file_is_live in attachments.iterator(
            chunk_size=BATCH_SIZE
        ):
            # A binned file still counts for the cap below (fewer deny rows, never less access).
            flows.attached_paths[graph_id].add(_path_key(path, item_type))
            if file_is_live:
                flows.live_file_ids[graph_id].append(file_id)
            else:
                logger.warning(
                    "Machine file access: flow {} is attached to the binned file '{}'; "
                    "no node row is written for it.",
                    graph_id,
                    path,
                )
        return flows


def _path_key(path: str, item_type: str) -> str:
    """The path as the cap compares it: a folder always ends with '/'."""
    if item_type == "folder" and not path.endswith("/"):
        return f"{path}/"
    return path


def _place(path_key: str, attached: set[str]) -> str:
    """Where a surface row lies against a flow's attachments, as the old flow cap judged it."""
    if path_key in attached or any(
        attached_path.endswith("/") and path_key.startswith(attached_path)
        for attached_path in attached
    ):
        return _INSIDE
    if path_key.endswith("/") and any(
        attached_path.startswith(path_key) for attached_path in attached
    ):
        return _BROADER
    return _OUTSIDE


def _warn(held: list | None, message: str, *args) -> None:
    """Log a warning now, or hold it in `held` for the caller to log (`_log_held`)."""
    if held is None:
        logger.warning(message, *args)
    else:
        held.append((message, args))


def _log_held(held: list) -> None:
    for message, args in held:
        logger.warning(message, *args)


def _log_over_grant(org_id, flow, machine, path: str, reason: str, held: list | None) -> None:
    _warn(
        held,
        "Machine file access over-grant: org={} flow={} machine={} path={} ({})",
        org_id,
        flow,
        machine,
        path,
        reason,
    )


def _granted_flags(node: Mapping, prefix: str | None) -> tuple[str, ...]:
    """The flags a code slot gets on each attachment, from its old flag columns."""
    if prefix is _VIEW_EVERY_ATTACHMENT:
        return _FLAGS_OF_GRANT["read"]
    return tuple(
        flag
        for grant, flags in _FLAGS_OF_GRANT.items()
        if node.get(f"{prefix}storage_grant_{grant}") is True
        for flag in flags
    )


def _grant_columns(prefix: str | None) -> list[str]:
    if prefix is _VIEW_EVERY_ATTACHMENT:
        return []
    return [f"{prefix}storage_grant_{grant}" for grant in _FLAGS_OF_GRANT]


def _raised(current: str, target: str) -> str:
    """A flag after the migration: a cap deny always lands; an allow only fills an unset flag."""
    if target == DENY:
        return DENY
    return current if current in (ALLOW, DENY) else ALLOW


def _chunks(items: Iterable, size: int) -> Iterator[list]:
    iterator = iter(items)
    while chunk := list(islice(iterator, size)):
        yield chunk


# ---------------------------------------------------------------------------
# Rows of live machines
# ---------------------------------------------------------------------------


def _merge_rows(
    item_model,
    owner_field: str,
    targets_by_owner: dict[int, dict[int, dict[str, str]]],
    new_row_fields: Mapping[int, dict] | None = None,
) -> None:
    """Write `{owner: {file: {flag: target}}}` into the owners' rows: add or raise, never lower.

    `new_row_fields` holds extra fields for a row created under an owner (its soft-delete state).
    """
    for owner_ids in _chunks(targets_by_owner, BATCH_SIZE):
        existing = {
            (getattr(row, f"{owner_field}_id"), row.storage_file_id): row
            for row in item_model.objects.filter(**{f"{owner_field}_id__in": owner_ids}).only(
                "pk", f"{owner_field}_id", "storage_file_id", *FLAGS
            )
        }
        created, updated = [], []
        for owner_id in owner_ids:
            for file_id, targets in targets_by_owner[owner_id].items():
                row = existing.get((owner_id, file_id))
                if row is None:
                    created.append(
                        item_model(
                            **{f"{owner_field}_id": owner_id},
                            storage_file_id=file_id,
                            **{flag: targets.get(flag, UNSET) for flag in FLAGS},
                            **(new_row_fields or {}).get(owner_id, {}),
                        )
                    )
                    continue
                raised = {
                    flag: _raised(getattr(row, flag), target) for flag, target in targets.items()
                }
                if any(getattr(row, flag) != value for flag, value in raised.items()):
                    for flag, value in raised.items():
                        setattr(row, flag, value)
                    updated.append(row)
        item_model.objects.bulk_create(created, batch_size=BATCH_SIZE)
        item_model.objects.bulk_update(updated, FLAGS, batch_size=BATCH_SIZE)


def _give_code_nodes_their_lists(apps, flows: _Flows) -> None:
    access_list_model = apps.get_model("tables", "NodeStorageAccessList")
    item_model = apps.get_model("tables", "NodeStorageAccessItem")
    for model_name, list_field, prefix in _CODE_SLOTS:
        node_model = apps.get_model("tables", model_name)
        columns = _grant_columns(prefix)
        nodes = node_model.objects.order_by("pk").values_list(
            "pk", "graph_id", f"{list_field}_id", *columns
        )
        for chunk in _chunks(nodes.iterator(chunk_size=BATCH_SIZE), BATCH_SIZE):
            list_ids: dict[int, int | None] = {}
            targets_by_node: dict[int, dict[int, dict[str, str]]] = {}
            for node_id, graph_id, list_id, *grants in chunk:
                flags = _granted_flags(dict(zip(columns, grants, strict=True)), prefix)
                file_ids = flows.live_file_ids.get(graph_id)
                if not flags or not file_ids:
                    continue
                list_ids[node_id] = list_id
                targets_by_node[node_id] = {
                    file_id: dict.fromkeys(flags, ALLOW) for file_id in file_ids
                }
            _create_missing_lists(node_model, list_field, access_list_model, list_ids)
            _merge_rows(
                item_model,
                "access_list",
                {list_ids[node_id]: targets for node_id, targets in targets_by_node.items()},
            )


def _create_missing_lists(node_model, list_field, access_list_model, list_ids: dict) -> None:
    """Give each node in `list_ids` without a list a new one; `list_ids` is filled in."""
    missing = [node_id for node_id, list_id in list_ids.items() if list_id is None]
    if not missing:
        return
    created = access_list_model.objects.bulk_create([access_list_model() for _ in missing])
    nodes = []
    for node_id, access_list in zip(missing, created, strict=True):
        node = node_model(pk=node_id)
        setattr(node, f"{list_field}_id", access_list.pk)
        nodes.append(node)
        list_ids[node_id] = access_list.pk
    node_model.objects.bulk_update(nodes, [list_field], batch_size=BATCH_SIZE)


# ---------------------------------------------------------------------------
# Task and agent nodes: the flow cap, and what their storage tools reached
# ---------------------------------------------------------------------------

_SOFT_DELETE_FIELDS = ("active", "soft_deleted_at", "soft_delete_batch")
_PRECEDENCE = {DENY: 2, ALLOW: 1}

# A row as the combination reads it: (file id, path, item type, file org id, flags by name).
_Row = tuple[int, str, str, int | None, dict[str, str]]


@dataclass(frozen=True)
class _AgentNodeModel:
    node_model: str
    own_surface_model: str
    own_row_model: str
    own_tool_model: str
    # FK from an own-surface row or tool to the own surface, and from the own surface to the node.
    own_surface_field: str
    node_field: str


_AGENT_NODE_MODELS = (
    _AgentNodeModel(
        "TaskNode",
        "InlineSurface",
        "InlineSurfaceStorageItem",
        "InlineSurfacePythonTool",
        "inline_surface",
        "task_node",
    ),
    _AgentNodeModel(
        "AgentNode",
        "AgentInlineSurface",
        "AgentInlineSurfaceStorageItem",
        "AgentInlineSurfacePythonTool",
        "agent_inline_surface",
        "agent_node",
    ),
)


def _storage_tool_ids(apps) -> set[int]:
    return set(
        apps.get_model("tables", "PythonCodeTool")
        .objects.filter(use_storage=True)
        .values_list("pk", flat=True)
    )


def _rows_by_owner(item_model, owner_field: str, owner_ids: Iterable[int]) -> dict[int, list[_Row]]:
    """Each owner's rows of live files.

    A row of a binned file reached nothing before (the run read live files only) and may
    not be linked to anything, so it is left out.
    """
    rows: dict[int, list[_Row]] = defaultdict(list)
    for owner_ids_chunk in _chunks(set(owner_ids), BATCH_SIZE):
        for owner_id, file_id, path, item_type, org_id, *flags in (
            item_model.objects.filter(
                storage_file__active=True, **{f"{owner_field}_id__in": owner_ids_chunk}
            )
            .order_by("pk")
            .values_list(
                f"{owner_field}_id",
                "storage_file_id",
                "storage_file__path",
                "storage_file__item_type",
                "storage_file__org_id",
                *FLAGS,
            )
        ):
            rows[owner_id].append(
                (file_id, path, item_type, org_id, dict(zip(FLAGS, flags, strict=True)))
            )
    return rows


def _connections_by_owner(
    tool_model, owner_field: str, owner_ids: Iterable[int]
) -> dict[int, list[tuple[int, str]]]:
    """Each owner's python tool connections, as (tool id, mode)."""
    connections: dict[int, list[tuple[int, str]]] = defaultdict(list)
    for owner_ids_chunk in _chunks(set(owner_ids), BATCH_SIZE):
        for owner_id, tool_id, mode in tool_model.objects.filter(
            **{f"{owner_field}_id__in": owner_ids_chunk}
        ).values_list(f"{owner_field}_id", "python_tool_id", "mode"):
            connections[owner_id].append((tool_id, mode))
    return connections


def _runs_a_storage_tool(
    connections: Iterable[tuple[int, str]], storage_tool_ids: set[int]
) -> bool:
    """Whether combined surfaces give the agent a tool with storage, as the run combined them.

    A tool denied by any of the surfaces lost every connection.
    """
    connections = list(connections)
    denied = {tool_id for tool_id, mode in connections if mode == DENY}
    return any(
        mode == ALLOW and tool_id in storage_tool_ids and tool_id not in denied
        for tool_id, mode in connections
    )


def _combined(rows: Iterable[_Row]) -> dict[int, _Row]:
    """The rows of several surfaces merged per file, as the run merged them: deny > allow > unset."""
    combined: dict[int, _Row] = {}
    for file_id, path, item_type, org_id, flags in rows:
        if file_id not in combined:
            combined[file_id] = (file_id, path, item_type, org_id, dict.fromkeys(FLAGS, UNSET))
        merged = combined[file_id][4]
        for flag in FLAGS:
            if _PRECEDENCE.get(flags.get(flag), 0) > _PRECEDENCE.get(merged[flag], 0):
                merged[flag] = flags[flag]
    return combined


def _own_surface_targets(
    rows: Iterable[_Row],
    runs_a_storage_tool: bool,
    attached: set[str],
    machine: tuple,
    held: list | None = None,
) -> dict[int, dict[str, str]]:
    """What a task or agent node's own surface needs so its agent keeps exactly what the flow gave.

    The run used the combined rows that allow something and lie inside the flow's
    attachments; a storage tool among the node's tools ran with every action on them. A
    file wholly outside the attachments gets a deny row; a folder broader than an
    attachment gets nothing (logged over-grant). `machine` is (org, flow, node) for logs;
    with `held`, the warnings are kept there instead of logged (`_warn`).
    """
    combined = list(_combined(rows).values())
    targets: dict[int, dict[str, str]] = {}
    reached: list[_Row] = []
    for row in combined:
        file_id, path, item_type, _, flags = row
        if ALLOW not in flags.values():
            continue
        place = _place(_path_key(path, item_type), attached)
        if place == _OUTSIDE:
            targets[file_id] = _DENY_ALL
        elif place == _BROADER:
            _log_over_grant(
                *machine, path, "surface folder broader than an attachment: no deny row", held
            )
        else:
            reached.append(row)
    if runs_a_storage_tool:
        targets |= _every_action_for_a_storage_tool(reached, combined, machine, held)
    return targets


def _every_action_for_a_storage_tool(
    reached: list[_Row], combined: list[_Row], machine: tuple, held: list | None = None
) -> dict[int, dict[str, str]]:
    """Every flag allowed on each file a storage tool reached; logs what that grants and what a deny still takes.

    The tool had every action on `reached` at run time. Each file not already allowed
    every flag is an over-grant (the agent gets the actions too). A deny on a combined row
    that is, covers or lies under a reached path now applies to the tool: the owner
    accepted that loss (D1, explicit denies are kept); each one is logged for the release
    notes. `machine` is (org, flow, machine) for logs; `held` as in `_own_surface_targets`.
    """
    targets = {}
    for file_id, path, _, _, flags in reached:
        targets[file_id] = _EVERY_ACTION
        if any(value != ALLOW for value in flags.values()):
            _log_over_grant(*machine, path, "storage tool: every action", held)
    reached_paths = [_path_key(path, item_type) for _, path, item_type, _, _ in reached]
    for _, path, item_type, _, flags in combined:
        path_key = _path_key(path, item_type)
        if not any(
            _covers(reached_path, path_key) or _covers(path_key, reached_path)
            for reached_path in reached_paths
        ):
            continue
        for flag in FLAGS:
            if flags[flag] == DENY:
                _warn(
                    held,
                    "Machine file access: storage tool: explicit deny now applies: org={} "
                    "flow={} machine={} path={} flag={}",
                    *machine,
                    path,
                    flag,
                )
    return targets


def _covers(outer: str, inner: str) -> bool:
    """Whether the row on path key `outer` reaches `inner`: the same path, or a folder holding it."""
    return outer == inner or (outer.endswith("/") and inner.startswith(outer))


@dataclass
class _AgentNodes:
    """The nodes of one task or agent node model, with their surfaces."""

    apps: object
    spec: _AgentNodeModel
    # node id -> (flow id, node name, soft-delete state)
    nodes: dict[int, tuple[int, str, dict]]
    listed_surface_ids: dict[int, set[int]]
    # node id -> (own surface id, its soft-delete state)
    own_surfaces: dict[int, tuple[int, dict]]

    @classmethod
    def read(cls, apps, spec: _AgentNodeModel) -> "_AgentNodes":
        # NOTE: one node model's nodes, surface links, surface rows and connections are held
        # in memory at once: fine up to roughly 10^5 rows. Beyond that, process the nodes in
        # chunks (read each chunk's surfaces and rows) instead.
        node_model = apps.get_model("tables", spec.node_model)
        nodes = {
            node_id: (graph_id, name, dict(zip(_SOFT_DELETE_FIELDS, state, strict=True)))
            for node_id, graph_id, name, *state in node_model.objects.values_list(
                "pk", "graph_id", "node_name", *_SOFT_DELETE_FIELDS
            ).iterator(chunk_size=BATCH_SIZE)
        }
        listed_surface_ids: dict[int, set[int]] = defaultdict(set)
        for node_id, surface_id in (
            node_model.objects.filter(surface_list__isnull=False)
            .values_list("pk", "surface_list")
            .iterator(chunk_size=BATCH_SIZE)
        ):
            listed_surface_ids[node_id].add(surface_id)
        own_surfaces = {
            node_id: (surface_id, dict(zip(_SOFT_DELETE_FIELDS, state, strict=True)))
            for node_id, surface_id, *state in apps.get_model("agents", spec.own_surface_model)
            .objects.values_list(f"{spec.node_field}_id", "pk", *_SOFT_DELETE_FIELDS)
            .iterator(chunk_size=BATCH_SIZE)
        }
        return cls(apps, spec, nodes, listed_surface_ids, own_surfaces)

    def model(self, name: str):
        return self.apps.get_model("agents", name)

    def machine(self, node_id: int) -> str:
        return f"{self.spec.node_model} {node_id} '{self.nodes[node_id][1]}'"

    def ensure_own_surfaces(self, node_ids: Iterable[int]) -> None:
        """Create an own surface for each of `node_ids` that has none, in the node's bin state."""
        missing = [node_id for node_id in node_ids if node_id not in self.own_surfaces]
        if not missing:
            return
        surface_model = self.model(self.spec.own_surface_model)
        created = surface_model.objects.bulk_create(
            [
                surface_model(**{f"{self.spec.node_field}_id": node_id}, **self.nodes[node_id][2])
                for node_id in missing
            ],
            batch_size=BATCH_SIZE,
        )
        for node_id, surface in zip(missing, created, strict=True):
            self.own_surfaces[node_id] = (surface.pk, self.nodes[node_id][2])


def _keep_what_each_agent_node_reached(
    apps, nodes: _AgentNodes, flows: _Flows, storage_tool_ids: set[int]
) -> None:
    """Write each node's flow cap and storage-tool allows into the node's own surface."""
    listed_ids = {surface_id for ids in nodes.listed_surface_ids.values() for surface_id in ids}
    own_ids = {surface_id for surface_id, _ in nodes.own_surfaces.values()}
    surface_rows = _rows_by_owner(
        apps.get_model("agents", "SurfaceStorageItem"), "surface", listed_ids
    )
    surface_tools = _connections_by_owner(
        apps.get_model("agents", "SurfacePythonTool"), "surface", listed_ids
    )
    own_rows = _rows_by_owner(
        nodes.model(nodes.spec.own_row_model), nodes.spec.own_surface_field, own_ids
    )
    own_tools = _connections_by_owner(
        nodes.model(nodes.spec.own_tool_model), nodes.spec.own_surface_field, own_ids
    )
    targets_by_node: dict[int, dict[int, dict[str, str]]] = {}
    for node_id, (graph_id, _, _) in nodes.nodes.items():
        listed = nodes.listed_surface_ids.get(node_id, ())
        own_surface_id = nodes.own_surfaces.get(node_id, (None, None))[0]
        targets = _own_surface_targets(
            [
                *(row for surface_id in listed for row in surface_rows.get(surface_id, ())),
                *own_rows.get(own_surface_id, ()),
            ],
            _runs_a_storage_tool(
                [
                    *(tool for surface_id in listed for tool in surface_tools.get(surface_id, ())),
                    *own_tools.get(own_surface_id, ()),
                ],
                storage_tool_ids,
            ),
            flows.attached_paths.get(graph_id, set()),
            (flows.org_ids.get(graph_id), graph_id, nodes.machine(node_id)),
        )
        if targets:
            targets_by_node[node_id] = targets
    nodes.ensure_own_surfaces(targets_by_node)
    _merge_rows(
        nodes.model(nodes.spec.own_row_model),
        nodes.spec.own_surface_field,
        {nodes.own_surfaces[node_id][0]: targets for node_id, targets in targets_by_node.items()},
        new_row_fields={
            nodes.own_surfaces[node_id][0]: nodes.own_surfaces[node_id][1]
            for node_id in targets_by_node
        },
    )


# ---------------------------------------------------------------------------
# Agents' realtime chats: what their storage tools reached
# ---------------------------------------------------------------------------

_CHAT_PLACES = ("all", "realtime")
_REALTIME = "realtime"


def _migrated_surface_name(agent_id: int, number: int = 1) -> str:
    """The name of the surface that keeps an agent's chat file access; with the owner, its marker.

    The agent's id keeps it unique among the organization's surfaces and stable when the
    agent is renamed, so a second run finds it again. `number` above 1 is the fallback
    when another surface already holds the plain name: "(agent 7, 2)", "(agent 7, 3)", ...
    """
    suffix = "" if number == 1 else f", {number}"
    return f"Migrated file access (agent {agent_id}{suffix})"


def _is_migrated_surface_name(name: str, agent_id: int) -> bool:
    """Whether `name` is one `_migrated_surface_name` gives `agent_id`, with any fallback number."""
    return re.fullmatch(rf"Migrated file access \(agent {agent_id}(, [0-9]+)?\)", name) is not None


def _first_free_migrated_surface_name(apps, org_id, agent_id: int) -> str:
    """The plain name, or the first numbered one no surface of the organization holds (binned ones count)."""
    taken = set(
        apps.get_model("agents", "Surface")
        .objects.filter(org_id=org_id, name__startswith=f"Migrated file access (agent {agent_id}")
        .values_list("name", flat=True)
    )
    number = 1
    while _migrated_surface_name(agent_id, number) in taken:
        number += 1
    return _migrated_surface_name(agent_id, number)


def _keep_what_storage_tools_reached_in_chats(apps, storage_tool_ids: set[int]) -> None:
    """Give each agent whose chat ran a storage tool one surface of its own keeping those actions.

    A chat combined the agent's default surfaces for all places or realtime and its owned
    surfaces without a default row; a storage tool there ran with every action on the
    combined rows that allow something (files of the agent's organization). Those files
    go, with every flag allowed, into a dedicated surface owned by the agent and made its
    default for realtime only: no flow node lists it and no other agent uses it, so it
    reaches that chat and nothing else. Existing surfaces are not changed. The surface is
    created in the agent's recycle-bin state, and a second run finds it again by its owner
    and name (`_migrated_surface_name`).
    """
    surface_model = apps.get_model("agents", "Surface")
    default_surface_model = apps.get_model("agents", "AgentDefaultSurface")
    with_default_row: dict[int, set[int]] = defaultdict(set)
    chat_surfaces: dict[int, set[int]] = defaultdict(set)
    for agent_id, surface_id, place in default_surface_model.objects.values_list(
        "agent_definition_id", "surface_id", "place"
    ):
        with_default_row[agent_id].add(surface_id)
        if place in _CHAT_PLACES:
            chat_surfaces[agent_id].add(surface_id)
    for agent_id, surface_id in surface_model.objects.filter(owner_agent__isnull=False).values_list(
        "owner_agent_id", "pk"
    ):
        if surface_id not in with_default_row[agent_id]:
            chat_surfaces[agent_id].add(surface_id)

    surface_ids = {surface_id for ids in chat_surfaces.values() for surface_id in ids}
    surface_tools = _connections_by_owner(
        apps.get_model("agents", "SurfacePythonTool"), "surface", surface_ids
    )
    agents_with_a_storage_tool = [
        agent_id
        for agent_id, surfaces in chat_surfaces.items()
        if _runs_a_storage_tool(
            (tool for surface_id in surfaces for tool in surface_tools.get(surface_id, ())),
            storage_tool_ids,
        )
    ]
    if not agents_with_a_storage_tool:
        return
    agents = {
        agent_id: (org_id, dict(zip(_SOFT_DELETE_FIELDS, state, strict=True)))
        for agent_id, org_id, *state in apps.get_model("agents", "AgentDefinition")
        .objects.filter(pk__in=agents_with_a_storage_tool)
        .values_list("pk", "org_id", *_SOFT_DELETE_FIELDS)
    }
    surface_rows = _rows_by_owner(
        apps.get_model("agents", "SurfaceStorageItem"),
        "surface",
        {
            surface_id
            for agent_id in agents_with_a_storage_tool
            for surface_id in chat_surfaces[agent_id]
        },
    )
    targets_by_agent: dict[int, dict[int, dict[str, str]]] = {}
    for agent_id, (org_id, _) in agents.items():
        combined = list(
            _combined(
                row
                for surface_id in chat_surfaces[agent_id]
                for row in surface_rows.get(surface_id, ())
            ).values()
        )
        reached = [row for row in combined if ALLOW in row[4].values() and row[3] == org_id]
        targets = _every_action_for_a_storage_tool(
            reached, combined, (org_id, None, f"realtime chat of agent {agent_id}")
        )
        if targets:
            targets_by_agent[agent_id] = targets
    if not targets_by_agent:
        return

    surfaces = _migrated_surfaces(
        apps, {agent_id: agents[agent_id] for agent_id in targets_by_agent}
    )
    _merge_rows(
        apps.get_model("agents", "SurfaceStorageItem"),
        "surface",
        {surfaces[agent_id][0]: targets for agent_id, targets in targets_by_agent.items()},
        new_row_fields={surface_id: state for surface_id, state in surfaces.values()},
    )


def _migrated_surfaces(apps, agents: dict[int, tuple]) -> dict[int, tuple[int, dict]]:
    """Each agent's dedicated chat surface, found or created, with its realtime default row.

    `agents` maps an agent id to (org id, soft-delete state). Returns agent id -> (surface
    id, soft-delete state of new rows under it).
    """
    surface_model = apps.get_model("agents", "Surface")
    default_surface_model = apps.get_model("agents", "AgentDefaultSurface")
    surfaces = {}
    # A re-run finds the agent's surface by owner and name, the fallback numbers included.
    for agent_id, name, surface_id, *state in (
        surface_model.objects.filter(
            owner_agent_id__in=agents, name__startswith="Migrated file access (agent "
        )
        .order_by("pk")
        .values_list("owner_agent_id", "name", "pk", *_SOFT_DELETE_FIELDS)
    ):
        if agent_id not in surfaces and _is_migrated_surface_name(name, agent_id):
            surfaces[agent_id] = (surface_id, dict(zip(_SOFT_DELETE_FIELDS, state, strict=True)))
    missing = [agent_id for agent_id in agents if agent_id not in surfaces]
    names = {
        agent_id: _first_free_migrated_surface_name(apps, agents[agent_id][0], agent_id)
        for agent_id in missing
    }
    created = surface_model.objects.bulk_create(
        [
            surface_model(
                org_id=agents[agent_id][0],
                name=names[agent_id],
                owner_agent_id=agent_id,
                **agents[agent_id][1],
            )
            for agent_id in missing
        ]
    )
    for agent_id, surface in zip(missing, created, strict=True):
        surfaces[agent_id] = (surface.pk, agents[agent_id][1])
        logger.warning(
            "Machine file access: created the surface '{}' owned by agent {} (org {}) to keep "
            "the file access its python tools with storage had in realtime chats.",
            names[agent_id],
            agent_id,
            agents[agent_id][0],
        )
    with_realtime_row = set(
        default_surface_model.objects.filter(
            surface_id__in=[surface_id for surface_id, _ in surfaces.values()], place=_REALTIME
        ).values_list("agent_definition_id", "surface_id")
    )
    default_surface_model.objects.bulk_create(
        [
            default_surface_model(
                agent_definition_id=agent_id, surface_id=surface_id, place=_REALTIME, **state
            )
            for agent_id, (surface_id, state) in surfaces.items()
            if (agent_id, surface_id) not in with_realtime_row
        ]
    )
    return surfaces


# ---------------------------------------------------------------------------
# Stored flow versions
# ---------------------------------------------------------------------------


class _UnreadableSnapshot(Exception):
    """A snapshot whose shape the conversion cannot read; it is left as it is."""


_SLOTS_BY_NODE_TYPE = {
    node_type: [
        (list_field, prefix) for model, list_field, prefix in _CODE_SLOTS if model == node_type
    ]
    for node_type, _, _ in _CODE_SLOTS
}
_AGENT_NODE_TYPES = {spec.node_model for spec in _AGENT_NODE_MODELS}
# Where a stored own surface keeps its python tool connections (import/export format).
_SNAPSHOT_TOOLS_KEY = "tools"
_SNAPSHOT_PYTHON_TOOLS_KEY = "PythonCodeTool"


def _convert_versions(apps, flows: _Flows, storage_tool_ids: set[int]) -> None:
    version_model = apps.get_model("tables", "GraphVersion")
    versions = version_model.objects.order_by("pk").only("pk", "graph_id", "snapshot")
    for chunk in _chunks(versions.iterator(chunk_size=VERSIONS_PER_CHUNK), VERSIONS_PER_CHUNK):
        lookups = _SnapshotLookups.read(apps, chunk, storage_tool_ids)
        changed = []
        for version in chunk:
            try:
                snapshot = _converted_snapshot(version, flows, lookups)
            except _UnreadableSnapshot as error:
                logger.warning(
                    "Machine file access: flow version {} of flow {} left as it is: {}",
                    version.pk,
                    version.graph_id,
                    error,
                )
                continue
            if snapshot != version.snapshot:
                version.snapshot = snapshot
                changed.append(version)
        version_model.objects.bulk_update(changed, ["snapshot"], batch_size=BATCH_SIZE)


def _snapshot_nodes(snapshot) -> list[dict]:
    nodes = snapshot.get("nodes") if isinstance(snapshot, dict) else None
    if not isinstance(nodes, list) or not all(isinstance(node, dict) for node in nodes):
        raise _UnreadableSnapshot("no list of nodes")
    return nodes


def _listed_surface_ids(node: dict) -> list[int]:
    surface_ids = node.get("surface_list") or []
    if not isinstance(surface_ids, list) or not all(
        type(surface_id) is int for surface_id in surface_ids
    ):
        raise _UnreadableSnapshot(f"node {node.get('id')}: surface_list is not a list of ids")
    return surface_ids


def _rows_under(container: dict, key: str, *, create: bool) -> list[dict]:
    """The row list `container[key]`; a missing one is created, or read as empty."""
    rows = container.get(key)
    if rows is None:
        if not create:
            return []
        rows = container[key] = []
    if not isinstance(rows, list) or not all(
        isinstance(row, dict) and type(row.get(_SNAPSHOT_FILE_KEY)) is int for row in rows
    ):
        raise _UnreadableSnapshot(f"'{key}' is not a list of file rows")
    return rows


def _snapshot_own_connections(node: dict, own_surface: dict | None) -> list[tuple[int, str]]:
    """The python tool connections a stored own surface keeps, as (tool id, mode)."""
    tools = (own_surface or {}).get(_SNAPSHOT_TOOLS_KEY) or {}
    connections = (tools.get(_SNAPSHOT_PYTHON_TOOLS_KEY) or []) if isinstance(tools, dict) else None
    if not isinstance(connections, list) or not all(
        isinstance(connection, dict) and type(connection.get("python_tool_id")) is int
        for connection in connections
    ):
        raise _UnreadableSnapshot(f"node {node.get('id')}: own surface tools are not readable")
    return [(connection["python_tool_id"], connection.get("mode")) for connection in connections]


@dataclass
class _SnapshotLookups:
    """What a chunk of snapshots' task and agent nodes point at."""

    surface_rows: dict[int, list[_Row]]
    surface_tools: dict[int, list[tuple[int, str]]]
    # file id -> (path, item type, org id), live files only
    files: dict[int, tuple[str, str, int | None]]
    storage_tool_ids: set[int]

    @classmethod
    def read(cls, apps, versions: list, storage_tool_ids: set[int]) -> "_SnapshotLookups":
        surface_ids: set[int] = set()
        file_ids: set[int] = set()
        for version in versions:
            try:
                nodes = _snapshot_nodes(version.snapshot)
            except _UnreadableSnapshot:
                continue
            for node in nodes:
                if node.get("node_type") not in _AGENT_NODE_TYPES:
                    continue
                surface_list = node.get("surface_list")
                if isinstance(surface_list, list):
                    surface_ids |= {pk for pk in surface_list if type(pk) is int}
                own_surface = node.get(_SNAPSHOT_OWN_SURFACE_KEY)
                own_rows = (
                    own_surface.get(_SNAPSHOT_OWN_ROWS_KEY)
                    if isinstance(own_surface, dict)
                    else None
                )
                if isinstance(own_rows, list):
                    file_ids |= {
                        row.get(_SNAPSHOT_FILE_KEY)
                        for row in own_rows
                        if isinstance(row, dict) and type(row.get(_SNAPSHOT_FILE_KEY)) is int
                    }
        files = {
            pk: (path, item_type, org_id)
            for pk, path, item_type, org_id in apps.get_model("tables", "StorageFile")
            .objects.filter(pk__in=file_ids, active=True)
            .values_list("pk", "path", "item_type", "org_id")
        }
        return cls(
            _rows_by_owner(apps.get_model("agents", "SurfaceStorageItem"), "surface", surface_ids),
            _connections_by_owner(
                apps.get_model("agents", "SurfacePythonTool"), "surface", surface_ids
            ),
            files,
            storage_tool_ids,
        )


def _converted_snapshot(version, flows: _Flows, lookups: _SnapshotLookups) -> dict:
    """A converted copy of the version's snapshot; the stored one is not touched.

    Raises:
        _UnreadableSnapshot: The snapshot has no list of node objects.
    """
    snapshot = deepcopy(version.snapshot)
    nodes = _snapshot_nodes(snapshot)
    for index, node in enumerate(nodes):
        # A node that cannot be read stays as stored; the version's other nodes are converted.
        converted = deepcopy(node)
        try:
            _convert_snapshot_node(converted, version, flows, lookups)
        except _UnreadableSnapshot as error:
            logger.warning(
                "Machine file access: node {} of flow version {} (flow {}) left as it is: {}",
                node.get("id"),
                version.pk,
                version.graph_id,
                error,
            )
            continue
        nodes[index] = converted
    return snapshot


def _convert_snapshot_node(node: dict, version, flows: _Flows, lookups: _SnapshotLookups) -> None:
    """Convert one stored node in place.

    Raises:
        _UnreadableSnapshot: The node does not have the shape a flow version stores.
    """
    file_ids = flows.live_file_ids.get(version.graph_id, [])
    node_type = node.get("node_type")
    for list_field, prefix in _SLOTS_BY_NODE_TYPE.get(node_type, ()):
        flags = _granted_flags(node, prefix)
        if flags and file_ids:
            _merge_snapshot_rows(
                _rows_under(node, list_field, create=True),
                {file_id: dict.fromkeys(flags, ALLOW) for file_id in file_ids},
            )
    if node_type in _AGENT_NODE_TYPES:
        _keep_what_a_snapshot_agent_node_reached(node, version, flows, lookups)


def _keep_what_a_snapshot_agent_node_reached(
    node: dict, version, flows: _Flows, lookups: _SnapshotLookups
) -> None:
    """The live rule for one stored task or agent node: its cap and storage-tool allows in its own surface."""
    own_surface = node.get(_SNAPSHOT_OWN_SURFACE_KEY)
    if own_surface is not None and not isinstance(own_surface, dict):
        raise _UnreadableSnapshot(f"node {node.get('id')}: inline_surface is not an object")
    own_rows = (
        []
        if own_surface is None
        else _rows_under(own_surface, _SNAPSHOT_OWN_ROWS_KEY, create=False)
    )
    listed = _listed_surface_ids(node)
    # Logged only once the node converted: a node left as stored gave nothing to log.
    held: list = []
    targets = _own_surface_targets(
        [
            *(row for surface_id in listed for row in lookups.surface_rows.get(surface_id, ())),
            *(
                (
                    row[_SNAPSHOT_FILE_KEY],
                    *lookups.files[row[_SNAPSHOT_FILE_KEY]],
                    {flag: row.get(flag) for flag in FLAGS},
                )
                for row in own_rows
                if row[_SNAPSHOT_FILE_KEY] in lookups.files
            ),
        ],
        _runs_a_storage_tool(
            [
                *(
                    tool
                    for surface_id in listed
                    for tool in lookups.surface_tools.get(surface_id, ())
                ),
                *_snapshot_own_connections(node, own_surface),
            ],
            lookups.storage_tool_ids,
        ),
        flows.attached_paths.get(version.graph_id, set()),
        (
            flows.org_ids.get(version.graph_id),
            version.graph_id,
            f"version {version.pk} {node.get('node_type')} '{node.get('node_name')}'",
        ),
        held,
    )
    if not targets:
        _log_held(held)
        return
    if own_surface is None:
        # The shape a version stores for an own surface (import/export inline surface).
        own_surface = node[_SNAPSHOT_OWN_SURFACE_KEY] = {
            "instructions": "",
            _SNAPSHOT_TOOLS_KEY: {},
            "knowledge": [],
        }
    _merge_snapshot_rows(_rows_under(own_surface, _SNAPSHOT_OWN_ROWS_KEY, create=True), targets)
    _log_held(held)


def _merge_snapshot_rows(rows: list[dict], targets_by_file: dict[int, dict[str, str]]) -> None:
    """Write `{file: {flag: target}}` into snapshot rows in place: add or raise, never lower."""
    by_file = {row.get(_SNAPSHOT_FILE_KEY): row for row in rows}
    for file_id, targets in targets_by_file.items():
        row = by_file.get(file_id)
        if row is None:
            row = {_SNAPSHOT_FILE_KEY: file_id, **dict.fromkeys(FLAGS, UNSET)}
            rows.append(row)
        for flag, target in targets.items():
            row[flag] = _raised(row.get(flag), target)
