"""Turn flow attachments and node boxes into Flow files, picks and local surface rows.

Used by migration 0327 with the historical models it is given. Nothing here imports app
code, so later changes to the app cannot change what the migration does. No machine may
lose a file action it had; where an exact conversion is hard, it gets more, and that is
logged. Before the upgrade a flow has attached files and folders; each code slot (Python,
Webhook Trigger, decision table pre code and post code) has Read / Write / Delete boxes
that apply to every attachment of its flow; File Extractor and Audio nodes read every
attachment; an agent or task node reaches the rows of its surfaces that lie inside the
attachments, and a storage python tool of such a node ran with every action on them.

- Each attachment becomes a row of its flow's Flow files. Its actions are the union of:
  List + View when the flow has a File Extractor or Audio node or a slot with Read; Edit
  when a slot has Write; Delete when a slot has Delete; per action, what the combined
  surfaces of each agent or task node of the flow allow on that path or inside it, with
  List wherever they allow View on a folder (View on a folder listed it, List lists it
  now); every action when such a node runs a storage tool on rows inside it. An
  attachment nothing used gets List + View. A row's own actions alone decide its item, so
  each row also gets the actions of every row covering it: an attached file inside an
  attached folder keeps what the folder gave it.
- Every slot with a box, and every File Extractor and Audio node, picks every row of its
  flow; a slot without a box picks nothing. A slot that had only some boxes gets every
  action of the rows it picks (over-grant, logged).
- An agent or task node running a storage tool gets, in its local surface, every action
  on each of its rows inside the attachments, created when missing; without it the tool
  would lose actions. A surface folder broader than an attachment reached nothing and now
  reaches the attached part, as the flow caps it (over-grant, logged).
- Every python tool counts as a storage tool: the tools' storage switch is gone, and each
  runs with the files its node reaches (over-grant for a tool that had it off).
- In an agent's voice chat a storage tool ran with every action on the chat's combined
  rows. Those files go, every flag allowed, into one new surface owned by the agent and
  made its default for voice chats only, so they reach that chat and nothing else.
- A stored flow version gets at its top level the flow's rows, each widened by what the
  version's own nodes needed of it and then by the rows covering it, so restoring it
  never gives a node less than it had.
  Each node picks as above from its stored boxes (a slot without a box holds an empty
  pick field), loses its boxes, and a task or agent node gets its storage tool's rows in
  its stored local surface. A snapshot that cannot be read is left as it is (logged), and
  so is each task or agent node that cannot be read.

Binned flows, nodes and surfaces are converted like live ones, so a restore from the bin
gives back what they had. Three losses stay, by the owner's decision, each logged with a
count for the release notes: an explicit deny in a storage tool's surfaces now applies to
the tool; the run-wide storage account that gave every python tool every action on the
paths of all agent and task nodes of a run is closed; an attachment to a binned file
gives nothing.

Re-runnable: row actions, picks and local surface rows are only added or raised, a
surface is created only when missing, and a snapshot that holds Flow files is already
converted, so a second run changes nothing.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from functools import reduce
from itertools import islice
from operator import or_

from loguru import logger

# The `rbac.models.enums.Permission` bits a row of Flow files holds, with their wire codes.
LIST, READ, UPDATE, DELETE = 128, 2, 4, 8
_ACTION_CODES = (("list", LIST), ("read", READ), ("update", UPDATE), ("delete", DELETE))
_EVERY_ACTION = LIST | READ | UPDATE | DELETE
_VIEW = LIST | READ

ALLOW, DENY, UNSET = "allow", "deny", "unset"
FLAGS = ("can_list", "can_view", "can_edit", "can_delete")
_BIT_OF_FLAG = {"can_list": LIST, "can_view": READ, "can_edit": UPDATE, "can_delete": DELETE}
_EVERY_FLAG = dict.fromkeys(FLAGS, ALLOW)

# What each box gave on every attachment of the flow.
_PERMISSIONS_OF_BOX = {"read": _VIEW, "write": UPDATE, "delete": DELETE}
# The box prefix of a machine that viewed every attachment without boxes.
_VIEWS_EVERY_ATTACHMENT = None

# (node model, its pick field, the prefix of its box columns)
_SLOTS = (
    ("PythonNode", "graph_storage_file_permissions", ""),
    ("WebhookTriggerNode", "graph_storage_file_permissions", ""),
    ("ClassificationDecisionTableNode", "pre_graph_storage_file_permissions", "pre_"),
    ("ClassificationDecisionTableNode", "post_graph_storage_file_permissions", "post_"),
    ("FileExtractorNode", "graph_storage_file_permissions", _VIEWS_EVERY_ATTACHMENT),
    ("AudioTranscriptionNode", "graph_storage_file_permissions", _VIEWS_EVERY_ATTACHMENT),
)

BATCH_SIZE = 500
VERSIONS_PER_CHUNK = 200

# Snapshot keys, as flow versions store them.
_FLOW_FILES_KEY = "storage_file_permissions"
_FILE_KEY = "storage_file"
_LOCAL_SURFACE_KEY = "inline_surface"
_LOCAL_ROWS_KEY = "storage_items"
_TOOLS_KEY = "tools"
_PYTHON_TOOLS_KEY = "PythonCodeTool"
# Keys a stored node may hold from per-node lists of files, which never shipped.
_PER_NODE_LIST_KEYS = ("storage_access_list", "pre_storage_access_list", "post_storage_access_list")


def convert_attachments_to_flow_files(apps) -> None:
    """Give every machine, live, binned and in stored versions, the file access it had."""
    report = _Report()
    flows = _Flows.read(apps)
    needs = _Needs()
    slots_with_boxes = _give_slots_their_picks(apps, flows, needs)
    storage_tool_ids = _storage_tool_ids(apps)
    for spec in _AGENT_NODE_MODELS:
        _keep_what_each_agent_node_reached(
            _AgentNodes.read(apps, spec), flows, needs, storage_tool_ids, report
        )
    _write_rows(apps, flows, needs, report)
    _count_slots_given_more(flows, slots_with_boxes, report)
    _keep_what_storage_tools_reached_in_chats(apps, storage_tool_ids, report)
    _convert_versions(apps, flows, storage_tool_ids)
    report.log()


# ---------------------------------------------------------------------------
# Flows, paths and the report
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Attachment:
    row_id: int
    file_id: int
    path_key: str


@dataclass
class _Flows:
    """Each flow's attachments, read once.

    `live_attachments` holds the attachments of live files, which become rows nodes pick.
    `stored_permissions` holds every row's actions, by row id, as the conversion leaves them.
    """

    live_attachments: dict[int, list[_Attachment]] = field(
        default_factory=lambda: defaultdict(list)
    )
    binned_row_ids: list[int] = field(default_factory=list)
    stored_permissions: dict[int, int] = field(default_factory=dict)

    @classmethod
    def read(cls, apps) -> "_Flows":
        flows = cls()
        rows = (
            apps.get_model("tables", "GraphStorageFilePermission")
            .objects.order_by("pk")
            .values_list(
                "pk",
                "graph_id",
                "storage_file_id",
                "storage_file__path",
                "storage_file__item_type",
                "storage_file__active",
                "permissions",
            )
        )
        for row_id, graph_id, file_id, path, item_type, file_is_live, permissions in rows.iterator(
            chunk_size=BATCH_SIZE
        ):
            flows.stored_permissions[row_id] = permissions
            if file_is_live:
                flows.live_attachments[graph_id].append(
                    _Attachment(row_id, file_id, _path_key(path, item_type))
                )
            else:
                flows.binned_row_ids.append(row_id)
        return flows

    def permissions_of(self, graph_id: int) -> dict[int, int]:
        """The actions of each row of a flow's live files after the conversion, by file id."""
        return {
            attachment.file_id: self.stored_permissions[attachment.row_id]
            for attachment in self.live_attachments.get(graph_id, ())
        }


class _Needs:
    """The actions machines needed on each attachment, by flow and file."""

    def __init__(self):
        self.by_flow: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))

    def add(self, graph_id: int, by_file: Mapping[int, int]) -> None:
        for file_id, permissions in by_file.items():
            self.by_flow[graph_id][file_id] |= permissions


# What the report counts, each with its log line: the over-grants, then the three losses
# the owner accepted.
_SLOT_GIVEN_MORE = "slot_given_more"
_UNUSED_ATTACHMENT = "unused_attachment"
_BROADER_SURFACE_FOLDER = "broader_surface_folder"
_STORAGE_TOOL_EVERY_ACTION = "storage_tool_every_action"
_DENY_NOW_APPLIES = "deny_now_applies"
_RUN_WIDE_ACCOUNT_CLOSED = "run_wide_account_closed"
_BINNED_ATTACHMENT = "binned_attachment"
_REPORT_LINES = {
    _SLOT_GIVEN_MORE: (
        "Flow files over-grant: {} code slots pick rows with actions beyond their boxes: "
        "a row holds what every machine of its flow needed (other slots, agent and task "
        "nodes' surfaces, storage tools), binned machines included"
    ),
    _UNUSED_ATTACHMENT: (
        "Flow files over-grant: {} attachments no machine used became rows with List and View"
    ),
    _BROADER_SURFACE_FOLDER: (
        "Flow files over-grant: {} agent or task nodes have a surface folder broader than an "
        "attachment, which reached nothing and now reaches the attached part"
    ),
    _STORAGE_TOOL_EVERY_ACTION: (
        "Flow files over-grant: {} agent or task nodes and voice chats run a storage tool; "
        "their local surface or a new surface allows every action on the files the tool "
        "reached, for the agent too"
    ),
    _DENY_NOW_APPLIES: (
        "Flow files, kept loss: {} agent or task nodes and voice chats run a storage tool "
        "under an explicit deny of their surfaces, which now applies to the tool (it had "
        "every action)"
    ),
    _RUN_WIDE_ACCOUNT_CLOSED: (
        "Flow files, kept loss: the run-wide storage account is closed in up to {} flows "
        "(those with an agent or task node running a storage tool): a python tool of an "
        "agent or task node now reaches only its own node's files, not the paths of every "
        "agent and task node of the run"
    ),
    _BINNED_ATTACHMENT: (
        "Flow files, kept loss: {} attachments to a binned file give nothing; their rows "
        "have no action and no node picks them"
    ),
}


class _Report:
    """Counts what the conversion gives beyond what machines had and what it takes away."""

    def __init__(self):
        self._objects: dict[str, set] = defaultdict(set)

    def add(self, kind: str, affected) -> None:
        self._objects[kind].add(affected)

    def log(self) -> None:
        """Log one line per kind of over-grant or loss that happened, with its count."""
        for kind, line in _REPORT_LINES.items():
            if self._objects[kind]:
                logger.warning(line, len(self._objects[kind]))


def _path_key(path: str, item_type: str) -> str:
    """The path as rows compare it: a folder always ends with '/'."""
    if item_type == "folder" and not path.endswith("/"):
        return f"{path}/"
    return path


def _covers(outer: str, inner: str) -> bool:
    """Whether the row on path key `outer` reaches `inner`: the same path, or a folder holding it."""
    return outer == inner or (outer.endswith("/") and inner.startswith(outer))


def _action_codes(permissions: int) -> list[str]:
    return [code for code, bit in _ACTION_CODES if permissions & bit]


def _slot_permissions(node: Mapping, prefix: str | None) -> int:
    """What a slot had on every attachment of its flow, from its boxes; 0 without a box."""
    if prefix is _VIEWS_EVERY_ATTACHMENT:
        return _VIEW
    permissions = 0
    for box, box_permissions in _PERMISSIONS_OF_BOX.items():
        if node.get(f"{prefix}storage_grant_{box}") is True:
            permissions |= box_permissions
    return permissions


def _box_columns(prefix: str | None) -> list[str]:
    if prefix is _VIEWS_EVERY_ATTACHMENT:
        return []
    return [f"{prefix}storage_grant_{box}" for box in _PERMISSIONS_OF_BOX]


def _chunks(items: Iterable, size: int) -> Iterator[list]:
    iterator = iter(items)
    while chunk := list(islice(iterator, size)):
        yield chunk


# ---------------------------------------------------------------------------
# Code slots, File Extractor and Audio nodes: picks
# ---------------------------------------------------------------------------


def _pick_links(node_model, pick_field: str):
    """The link table of a pick field, and its columns naming the node and the picked row."""
    pick = node_model._meta.get_field(pick_field)
    links = pick.remote_field.through
    return (
        links,
        links._meta.get_field(pick.m2m_field_name()).attname,
        links._meta.get_field(pick.m2m_reverse_field_name()).attname,
    )


def _give_slots_their_picks(
    apps, flows: _Flows, needs: _Needs
) -> dict[tuple[str, str, int], tuple[int, int]]:
    """Make each slot with a box, and each viewing node, pick every row of its flow.

    Returns each slot with a box that picked something, by (node model, pick field, node
    id): its flow and the actions its boxes gave.
    """
    slots_with_boxes: dict[tuple[str, str, int], tuple[int, int]] = {}
    for model_name, pick_field, prefix in _SLOTS:
        node_model = apps.get_model("tables", model_name)
        links, node_column, row_column = _pick_links(node_model, pick_field)
        columns = _box_columns(prefix)
        nodes = node_model.objects.order_by("pk").values_list("pk", "graph_id", *columns)
        for chunk in _chunks(nodes.iterator(chunk_size=BATCH_SIZE), BATCH_SIZE):
            picks = []
            for node_id, graph_id, *boxes in chunk:
                permissions = _slot_permissions(dict(zip(columns, boxes, strict=True)), prefix)
                attachments = flows.live_attachments.get(graph_id, ())
                if not permissions or not attachments:
                    continue
                needs.add(graph_id, {attachment.file_id: permissions for attachment in attachments})
                if prefix is not _VIEWS_EVERY_ATTACHMENT:
                    slots_with_boxes[model_name, pick_field, node_id] = (graph_id, permissions)
                picks.extend(
                    links(**{node_column: node_id, row_column: attachment.row_id})
                    for attachment in attachments
                )
            links.objects.bulk_create(picks, batch_size=BATCH_SIZE, ignore_conflicts=True)
    return slots_with_boxes


def _raised_by_covering_rows(permissions: Mapping[_Attachment, int]) -> dict[_Attachment, int]:
    """Each attachment's actions joined with those of every attachment covering it.

    A row alone decides its item, so a row inside an attached folder keeps what the folder
    gave it.
    """
    # NOTE: quadratic in a flow's attachments, which the storage policy size keeps to a few dozen.
    return {
        inner: reduce(
            or_,
            (
                outer_permissions
                for outer, outer_permissions in permissions.items()
                if _covers(outer.path_key, inner.path_key)
            ),
        )
        for inner in permissions
    }


def _write_rows(apps, flows: _Flows, needs: _Needs, report: _Report) -> None:
    """Give each row the actions its machines needed, or List + View when none did; never lower.

    A row is then raised by every row covering it.
    """
    targets: dict[int, int] = {}
    for graph_id, attachments in flows.live_attachments.items():
        needed = needs.by_flow.get(graph_id, {})
        own: dict[_Attachment, int] = {}
        for attachment in attachments:
            if not needed.get(attachment.file_id):
                report.add(_UNUSED_ATTACHMENT, attachment.row_id)
            own[attachment] = flows.stored_permissions[attachment.row_id] | (
                needed.get(attachment.file_id) or _VIEW
            )
        for attachment, permissions in _raised_by_covering_rows(own).items():
            targets[attachment.row_id] = permissions
    for row_id in flows.binned_row_ids:
        report.add(_BINNED_ATTACHMENT, row_id)
    row_model = apps.get_model("tables", "GraphStorageFilePermission")
    changed = []
    for row_id, target in targets.items():
        permissions = flows.stored_permissions[row_id] | target
        if permissions != flows.stored_permissions[row_id]:
            flows.stored_permissions[row_id] = permissions
            changed.append(row_model(pk=row_id, permissions=permissions))
    row_model.objects.bulk_update(changed, ["permissions"], batch_size=BATCH_SIZE)


def _count_slots_given_more(
    flows: _Flows,
    slots_with_boxes: Mapping[tuple[str, str, int], tuple[int, int]],
    report: _Report,
) -> None:
    for slot, (graph_id, permissions) in slots_with_boxes.items():
        if any(row & ~permissions for row in flows.permissions_of(graph_id).values()):
            report.add(_SLOT_GIVEN_MORE, slot)


# ---------------------------------------------------------------------------
# Task and agent nodes: what their surfaces and storage tools reached
# ---------------------------------------------------------------------------

_SOFT_DELETE_FIELDS = ("active", "soft_deleted_at", "soft_delete_batch")
_PRECEDENCE = {DENY: 2, ALLOW: 1}

# A row as the combination reads it: (file id, path, item type, file org id, flags by name).
_Row = tuple[int, str, str, int | None, dict[str, str]]


@dataclass(frozen=True)
class _AgentNodeModel:
    node_model: str
    local_surface_model: str
    local_row_model: str
    local_tool_model: str
    # FK from a local surface row or tool to the local surface, and from the surface to the node.
    local_surface_field: str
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
    """Every python tool: each runs with the files its node reaches.

    The tools' storage switch is gone (`tables.0320_remove_pythoncodetool_use_storage`), and
    the models may already have moved to the tools app (`tables.0327_move_tools_to_tools_app`)
    at this point of the graph, so the model is looked up where it is. A tool that had the
    switch off now counts too: an over-grant, never less.
    """
    try:
        tool_model = apps.get_model("tables", "PythonCodeTool")
    except LookupError:
        tool_model = apps.get_model("tools", "PythonCodeTool")
    return set(tool_model._base_manager.values_list("pk", flat=True))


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


def _allowed_permissions(flags: Mapping[str, str], path_key: str) -> int:
    """The actions a surface row allows; View on a folder also needs List, as View listed it."""
    allowed = sum(bit for flag, bit in _BIT_OF_FLAG.items() if flags.get(flag) == ALLOW)
    if path_key.endswith("/") and allowed & READ:
        allowed |= LIST
    return allowed


@dataclass
class _AgentNodeReach:
    """What one task or agent node reached in its flow before the upgrade.

    Attributes:
        needs: The actions it needed on each attachment, by the attached file's id.
        local_targets: What its local surface needs so its storage tool keeps every
            action, by file id: every flag allowed.
    """

    needs: dict[int, int] = field(default_factory=lambda: defaultdict(int))
    local_targets: dict[int, dict[str, str]] = field(default_factory=dict)


def _agent_node_reach(
    rows: Iterable[_Row],
    runs_a_storage_tool: bool,
    attachments: Iterable[_Attachment],
    machine,
    report: _Report | None,
) -> _AgentNodeReach:
    """What a task or agent node with these combined rows reached in a flow with these attachments.

    The run used the combined rows that allow something and lie inside an attachment; a
    storage tool among the node's tools ran with every action on them. `machine` names
    the node in the report; without a report nothing is counted.
    """
    attachments = list(attachments)
    reach = _AgentNodeReach()
    combined = list(_combined(rows).values())
    reached: list[tuple[_Row, list[int]]] = []
    for row in combined:
        file_id, path, item_type, _, flags = row
        path_key = _path_key(path, item_type)
        allowed = _allowed_permissions(flags, path_key)
        if not allowed:
            continue
        holders = [
            attachment.file_id
            for attachment in attachments
            if _covers(attachment.path_key, path_key)
        ]
        for holder in holders:
            reach.needs[holder] |= allowed
        if holders:
            reached.append((row, holders))
        elif report is not None and any(
            _covers(path_key, attachment.path_key) for attachment in attachments
        ):
            report.add(_BROADER_SURFACE_FOLDER, machine)
    if not runs_a_storage_tool or not reached:
        return reach
    reached_paths = []
    for (file_id, path, item_type, _, flags), holders in reached:
        for holder in holders:
            reach.needs[holder] = _EVERY_ACTION
        reach.local_targets[file_id] = _EVERY_FLAG
        reached_paths.append(_path_key(path, item_type))
        if report is not None and any(value != ALLOW for value in flags.values()):
            report.add(_STORAGE_TOOL_EVERY_ACTION, machine)
    if report is not None and _a_deny_meets(combined, reached_paths):
        report.add(_DENY_NOW_APPLIES, machine)
    return reach


def _a_deny_meets(combined: Iterable[_Row], reached_paths: list[str]) -> bool:
    """Whether a deny of the combined rows lies on, around or inside a path a storage tool reached."""
    for _, path, item_type, _, flags in combined:
        if DENY not in flags.values():
            continue
        path_key = _path_key(path, item_type)
        if any(
            _covers(reached_path, path_key) or _covers(path_key, reached_path)
            for reached_path in reached_paths
        ):
            return True
    return False


def _known_flag(value) -> str:
    """A stored flag value; one that is missing or not a known value reads as unset."""
    return value if isinstance(value, str) and value in (ALLOW, DENY, UNSET) else UNSET


def _raised(current: str | None, target: str) -> str:
    """A flag after the migration: an allow fills an unset flag and never lifts a deny."""
    return current if current in (ALLOW, DENY) else target


def _merge_rows(
    item_model,
    owner_field: str,
    targets_by_owner: dict[int, dict[int, dict[str, str]]],
    new_row_fields: Mapping[int, dict] | None = None,
) -> None:
    """Write `{owner: {file: {flag: allow}}}` into the owners' rows: add or raise, never lower.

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


@dataclass
class _AgentNodes:
    """The nodes of one task or agent node model, with their surfaces."""

    apps: object
    spec: _AgentNodeModel
    # node id -> (flow id, soft-delete state)
    nodes: dict[int, tuple[int, dict]]
    listed_surface_ids: dict[int, set[int]]
    # node id -> (local surface id, its soft-delete state)
    local_surfaces: dict[int, tuple[int, dict]]

    @classmethod
    def read(cls, apps, spec: _AgentNodeModel) -> "_AgentNodes":
        # NOTE: one node model's nodes, surface links, surface rows and connections are held
        # in memory at once: fine up to roughly 10^5 rows. Beyond that, process the nodes in
        # chunks (read each chunk's surfaces and rows) instead.
        node_model = apps.get_model("tables", spec.node_model)
        nodes = {
            node_id: (graph_id, dict(zip(_SOFT_DELETE_FIELDS, state, strict=True)))
            for node_id, graph_id, *state in node_model.objects.values_list(
                "pk", "graph_id", *_SOFT_DELETE_FIELDS
            ).iterator(chunk_size=BATCH_SIZE)
        }
        listed_surface_ids: dict[int, set[int]] = defaultdict(set)
        for node_id, surface_id in (
            node_model.objects.filter(surface_list__isnull=False)
            .values_list("pk", "surface_list")
            .iterator(chunk_size=BATCH_SIZE)
        ):
            listed_surface_ids[node_id].add(surface_id)
        local_surfaces = {
            node_id: (surface_id, dict(zip(_SOFT_DELETE_FIELDS, state, strict=True)))
            for node_id, surface_id, *state in apps.get_model("agents", spec.local_surface_model)
            .objects.values_list(f"{spec.node_field}_id", "pk", *_SOFT_DELETE_FIELDS)
            .iterator(chunk_size=BATCH_SIZE)
        }
        return cls(apps, spec, nodes, listed_surface_ids, local_surfaces)

    def model(self, name: str):
        return self.apps.get_model("agents", name)

    def ensure_local_surfaces(self, node_ids: Iterable[int]) -> None:
        """Create a local surface for each of `node_ids` that has none, in the node's bin state."""
        missing = [node_id for node_id in node_ids if node_id not in self.local_surfaces]
        if not missing:
            return
        surface_model = self.model(self.spec.local_surface_model)
        created = surface_model.objects.bulk_create(
            [
                surface_model(**{f"{self.spec.node_field}_id": node_id}, **self.nodes[node_id][1])
                for node_id in missing
            ],
            batch_size=BATCH_SIZE,
        )
        for node_id, surface in zip(missing, created, strict=True):
            self.local_surfaces[node_id] = (surface.pk, self.nodes[node_id][1])


def _keep_what_each_agent_node_reached(
    nodes: _AgentNodes,
    flows: _Flows,
    needs: _Needs,
    storage_tool_ids: set[int],
    report: _Report,
) -> None:
    """Add what each node needed to its flow's rows, and its storage tool's rows to its local surface."""
    listed_ids = {surface_id for ids in nodes.listed_surface_ids.values() for surface_id in ids}
    local_ids = {surface_id for surface_id, _ in nodes.local_surfaces.values()}
    surface_rows = _rows_by_owner(
        nodes.model("SurfaceStorageItem"), "surface", listed_ids
    )
    surface_tools = _connections_by_owner(nodes.model("SurfacePythonTool"), "surface", listed_ids)
    local_rows = _rows_by_owner(
        nodes.model(nodes.spec.local_row_model), nodes.spec.local_surface_field, local_ids
    )
    local_tools = _connections_by_owner(
        nodes.model(nodes.spec.local_tool_model), nodes.spec.local_surface_field, local_ids
    )
    targets_by_node: dict[int, dict[int, dict[str, str]]] = {}
    for node_id, (graph_id, _) in nodes.nodes.items():
        listed = nodes.listed_surface_ids.get(node_id, ())
        local_surface_id = nodes.local_surfaces.get(node_id, (None, None))[0]
        runs_a_storage_tool = _runs_a_storage_tool(
            [
                *(tool for surface_id in listed for tool in surface_tools.get(surface_id, ())),
                *local_tools.get(local_surface_id, ()),
            ],
            storage_tool_ids,
        )
        if runs_a_storage_tool:
            report.add(_RUN_WIDE_ACCOUNT_CLOSED, graph_id)
        reach = _agent_node_reach(
            [
                *(row for surface_id in listed for row in surface_rows.get(surface_id, ())),
                *local_rows.get(local_surface_id, ()),
            ],
            runs_a_storage_tool,
            flows.live_attachments.get(graph_id, ()),
            (nodes.spec.node_model, node_id),
            report,
        )
        needs.add(graph_id, reach.needs)
        if reach.local_targets:
            targets_by_node[node_id] = reach.local_targets
    nodes.ensure_local_surfaces(targets_by_node)
    _merge_rows(
        nodes.model(nodes.spec.local_row_model),
        nodes.spec.local_surface_field,
        {nodes.local_surfaces[node_id][0]: targets for node_id, targets in targets_by_node.items()},
        new_row_fields={
            nodes.local_surfaces[node_id][0]: nodes.local_surfaces[node_id][1]
            for node_id in targets_by_node
        },
    )


# ---------------------------------------------------------------------------
# Agents' voice chats: what their storage tools reached
# ---------------------------------------------------------------------------

_CHAT_PLACES = ("all", "realtime")
_VOICE_CHAT_PLACE = "realtime"


def _migrated_surface_name(agent_id: int, number: int = 1) -> str:
    """The name of the surface that keeps an agent's voice chat file access; with the owner, its marker.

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


def _keep_what_storage_tools_reached_in_chats(
    apps, storage_tool_ids: set[int], report: _Report
) -> None:
    """Give each agent whose voice chat ran a storage tool one surface of its own keeping those actions.

    A chat combined the agent's default surfaces for all places or voice chats and its
    owned surfaces without a default row; a storage tool there ran with every action on
    the combined rows that allow something (files of the agent's organization). Those
    files go, with every flag allowed, into a dedicated surface owned by the agent and
    made its default for voice chats only: no flow node lists it and no other agent uses
    it, so it reaches that chat and nothing else. Existing surfaces are not changed. The
    surface is created in the agent's recycle-bin state, and a second run finds it again
    by its owner and name (`_migrated_surface_name`).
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
        combined = [
            row
            for row in _combined(
                row
                for surface_id in chat_surfaces[agent_id]
                for row in surface_rows.get(surface_id, ())
            ).values()
            if row[3] == org_id
        ]
        reached = [row for row in combined if ALLOW in row[4].values()]
        if not reached:
            continue
        machine = ("voice chat of agent", agent_id)
        targets_by_agent[agent_id] = {row[0]: _EVERY_FLAG for row in reached}
        if any(value != ALLOW for row in reached for value in row[4].values()):
            report.add(_STORAGE_TOOL_EVERY_ACTION, machine)
        if _a_deny_meets(combined, [_path_key(row[1], row[2]) for row in reached]):
            report.add(_DENY_NOW_APPLIES, machine)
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
    """Each agent's dedicated voice chat surface, found or created, with its voice chat default row.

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
            "Flow files: created the surface '{}' owned by agent {} (org {}) to keep the file "
            "access its python tools with storage had in voice chats.",
            names[agent_id],
            agent_id,
            agents[agent_id][0],
        )
    with_voice_chat_row = set(
        default_surface_model.objects.filter(
            surface_id__in=[surface_id for surface_id, _ in surfaces.values()],
            place=_VOICE_CHAT_PLACE,
        ).values_list("agent_definition_id", "surface_id")
    )
    default_surface_model.objects.bulk_create(
        [
            default_surface_model(
                agent_definition_id=agent_id,
                surface_id=surface_id,
                place=_VOICE_CHAT_PLACE,
                **state,
            )
            for agent_id, (surface_id, state) in surfaces.items()
            if (agent_id, surface_id) not in with_voice_chat_row
        ]
    )
    return surfaces


# ---------------------------------------------------------------------------
# Stored flow versions
# ---------------------------------------------------------------------------


class _UnreadableSnapshot(Exception):
    """A snapshot, or one of its nodes, whose shape the conversion cannot read; it is left as it is."""


_SLOTS_BY_NODE_TYPE = {
    node_type: [(pick_field, prefix) for model, pick_field, prefix in _SLOTS if model == node_type]
    for node_type, _, _ in _SLOTS
}
_AGENT_NODE_TYPES = {spec.node_model for spec in _AGENT_NODE_MODELS}


def _convert_versions(apps, flows: _Flows, storage_tool_ids: set[int]) -> None:
    version_model = apps.get_model("tables", "GraphVersion")
    versions = version_model.objects.order_by("pk").only("pk", "graph_id", "snapshot")
    for chunk in _chunks(versions.iterator(chunk_size=VERSIONS_PER_CHUNK), VERSIONS_PER_CHUNK):
        lookups = _SnapshotLookups.read(apps, chunk, storage_tool_ids)
        changed = []
        for version in chunk:
            if isinstance(version.snapshot, dict) and _FLOW_FILES_KEY in version.snapshot:
                continue
            try:
                snapshot = _converted_snapshot(version, flows, lookups)
            except _UnreadableSnapshot as error:
                logger.warning(
                    "Flow files: flow version {} of flow {} left as it is: {}",
                    version.pk,
                    version.graph_id,
                    error,
                )
                continue
            version.snapshot = snapshot
            changed.append(version)
        version_model.objects.bulk_update(changed, ["snapshot"], batch_size=BATCH_SIZE)


def _node_type_of(node: dict) -> str | None:
    """A stored node's type; None when it holds none.

    Raises:
        _UnreadableSnapshot: The type is not a string.
    """
    node_type = node.get("node_type")
    if node_type is not None and not isinstance(node_type, str):
        raise _UnreadableSnapshot(f"node {node.get('id')}: node_type is not a string")
    return node_type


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


def _local_surface_of(node: dict) -> dict | None:
    local_surface = node.get(_LOCAL_SURFACE_KEY)
    if local_surface is not None and not isinstance(local_surface, dict):
        raise _UnreadableSnapshot(f"node {node.get('id')}: inline_surface is not an object")
    return local_surface


def _local_rows_of(local_surface: dict | None, *, create: bool) -> list[dict]:
    """The rows of a stored local surface; a missing list is created, or read as empty."""
    if local_surface is None:
        return []
    rows = local_surface.get(_LOCAL_ROWS_KEY)
    if rows is None:
        if not create:
            return []
        rows = local_surface[_LOCAL_ROWS_KEY] = []
    if not isinstance(rows, list) or not all(
        isinstance(row, dict) and type(row.get(_FILE_KEY)) is int for row in rows
    ):
        raise _UnreadableSnapshot(f"'{_LOCAL_ROWS_KEY}' is not a list of file rows")
    return rows


def _local_connections_of(node: dict, local_surface: dict | None) -> list[tuple[int, str]]:
    """The python tool connections a stored local surface keeps, as (tool id, mode)."""
    tools = (local_surface or {}).get(_TOOLS_KEY) or {}
    connections = (tools.get(_PYTHON_TOOLS_KEY) or []) if isinstance(tools, dict) else None
    if not isinstance(connections, list) or not all(
        isinstance(connection, dict) and type(connection.get("python_tool_id")) is int
        for connection in connections
    ):
        raise _UnreadableSnapshot(f"node {node.get('id')}: local surface tools are not readable")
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
                node_type = node.get("node_type")
                if not isinstance(node_type, str) or node_type not in _AGENT_NODE_TYPES:
                    continue
                surface_list = node.get("surface_list")
                if isinstance(surface_list, list):
                    surface_ids |= {pk for pk in surface_list if type(pk) is int}
                local_surface = node.get(_LOCAL_SURFACE_KEY)
                local_rows = (
                    local_surface.get(_LOCAL_ROWS_KEY) if isinstance(local_surface, dict) else None
                )
                if isinstance(local_rows, list):
                    file_ids |= {
                        row.get(_FILE_KEY)
                        for row in local_rows
                        if isinstance(row, dict) and type(row.get(_FILE_KEY)) is int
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
    attachments = flows.live_attachments.get(version.graph_id, [])
    every_file_id = sorted(attachment.file_id for attachment in attachments)
    needed: dict[int, int] = defaultdict(int)
    for index, node in enumerate(nodes):
        try:
            node_type = _node_type_of(node)
        except _UnreadableSnapshot as error:
            _log_node_left_as_stored(node, version, error)
            continue
        for pick_field, prefix in _SLOTS_BY_NODE_TYPE.get(node_type, ()):
            permissions = _slot_permissions(node, prefix)
            for file_id in every_file_id:
                needed[file_id] |= permissions
            node[pick_field] = list(every_file_id) if permissions else []
            for box in _box_columns(prefix):
                node.pop(box, None)
        for key in _PER_NODE_LIST_KEYS:
            node.pop(key, None)
        if node_type not in _AGENT_NODE_TYPES:
            continue
        # A node that cannot be read stays as stored; the version's other nodes are converted.
        converted = deepcopy(node)
        try:
            reach = _keep_what_a_stored_agent_node_reached(converted, version, flows, lookups)
        except _UnreadableSnapshot as error:
            _log_node_left_as_stored(node, version, error)
            continue
        nodes[index] = converted
        for file_id, permissions in reach.needs.items():
            needed[file_id] |= permissions
    permissions_now = flows.permissions_of(version.graph_id)
    raised = {
        attachment.file_id: permissions
        for attachment, permissions in _raised_by_covering_rows(
            {
                attachment: permissions_now[attachment.file_id] | needed[attachment.file_id]
                for attachment in attachments
            }
        ).items()
    }
    snapshot[_FLOW_FILES_KEY] = [
        {_FILE_KEY: file_id, "actions": _action_codes(raised[file_id])} for file_id in every_file_id
    ]
    return snapshot


def _log_node_left_as_stored(node: dict, version, error: _UnreadableSnapshot) -> None:
    logger.warning(
        "Flow files: node {} of flow version {} (flow {}) left as it is: {}",
        node.get("id"),
        version.pk,
        version.graph_id,
        error,
    )


def _keep_what_a_stored_agent_node_reached(
    node: dict, version, flows: _Flows, lookups: _SnapshotLookups
) -> _AgentNodeReach:
    """The live rule for one stored task or agent node: its storage tool's rows go into its local surface.

    Raises:
        _UnreadableSnapshot: The node does not have the shape a flow version stores.
    """
    local_surface = _local_surface_of(node)
    local_rows = _local_rows_of(local_surface, create=False)
    listed = _listed_surface_ids(node)
    reach = _agent_node_reach(
        [
            *(row for surface_id in listed for row in lookups.surface_rows.get(surface_id, ())),
            *(
                (
                    row[_FILE_KEY],
                    *lookups.files[row[_FILE_KEY]],
                    {flag: _known_flag(row.get(flag)) for flag in FLAGS},
                )
                for row in local_rows
                if row[_FILE_KEY] in lookups.files
            ),
        ],
        _runs_a_storage_tool(
            [
                *(
                    tool
                    for surface_id in listed
                    for tool in lookups.surface_tools.get(surface_id, ())
                ),
                *_local_connections_of(node, local_surface),
            ],
            lookups.storage_tool_ids,
        ),
        flows.live_attachments.get(version.graph_id, ()),
        None,
        None,
    )
    if not reach.local_targets:
        return reach
    if local_surface is None:
        # The shape a version stores for a local surface (the export's inline surface).
        local_surface = node[_LOCAL_SURFACE_KEY] = {
            "instructions": "",
            _TOOLS_KEY: {},
            "knowledge": [],
        }
    rows = _local_rows_of(local_surface, create=True)
    by_file = {row[_FILE_KEY]: row for row in rows}
    for file_id, targets in reach.local_targets.items():
        row = by_file.get(file_id)
        if row is None:
            row = {_FILE_KEY: file_id, **dict.fromkeys(FLAGS, UNSET)}
            rows.append(row)
        for flag, target in targets.items():
            row[flag] = _raised(row.get(flag), target)
    return reach
