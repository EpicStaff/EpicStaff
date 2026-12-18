"""File access in flow versions: kept in each snapshot, brought back by a restore or a new flow.

A snapshot holds the flow's Flow files at its top level as the flow's save carries them
(`FLOW_FILES_KEY`: `[{"storage_file": 12, "actions": ["list", "read"]}]`), and each node with
pick fields each of them as the storage files of the rows it picks
(`graph_storage_file_permissions: [12]`; on a decision table node `pre_…` and `post_…`).
A task or agent node keeps its own surface's rows under `inline_surface.storage_items`,
each `{storage_file, can_list, can_view, can_edit, can_delete}`. Ids and actions only: no
names, no paths. They are added after the export serializers ran (`_add_to_snapshot`), so
an export never holds them.

A snapshot without the top-level key, or a node without one of its pick fields, holds
nothing to bring back there: a restore leaves the flow's rows, or that node's picks, as
they are.
"""

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import partial

from agents.models.surface_models import StorageAccess, ToolMode
from django.db.models import Model
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, FILE_ACCESS_FLAGS
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE, kind_for
from rbac.models.enums import Permission
from tables.import_export.constants import NODE_MAPPING_KEY
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.strategies.nodes.node_maps import NODE_RELATIONS
from tables.models import Graph, PythonCodeTool, StorageFile
from tables.services.machine_file_access.ceiling import DroppedFileAccess, _resolver_for_user
from tables.services.machine_file_access.compiler import FileAccessRow, _entry_path
from tables.services.machine_file_access.copying import NodePicksToCopy
from tables.services.machine_file_access.errors import FLOW_FILES_KEY
from tables.services.machine_file_access.flow_files import (
    FLOW_FILE_ACTIONS,
    NODE_FILE_ACCESS_SLOTS,
    FlowFilesOfRun,
    flow_file_actions,
    flow_file_permissions,
)
from tables.services.machine_file_access.rows import (
    _FLAG_NAMES,
    _INLINE_SURFACE_ROWS,
    _show_only_viewable_files,
)

_FILE_KEY = "storage_file"
_INLINE_SURFACE_KEY = "inline_surface"
_INLINE_ROWS_KEY = "storage_items"
_REFERENCE_NAMES_KEY = "reference_names"

_VersionRow = tuple[int, FileAccessRow]


def _add_to_snapshot(graph: Model, snapshot: dict) -> None:
    """Add `graph`'s Flow files, its nodes' picks and their own surfaces' rows to its snapshot, in place.

    Every pick field of a node gets its key, empty without picks. Constant queries: one
    for the rows, one per pick field, one per own-surface row model.
    """
    flow_files = FlowFilesOfRun(graph.pk)
    snapshot[FLOW_FILES_KEY] = [
        {_FILE_KEY: file_id, "actions": flow_file_actions(permissions)}
        for file_id, (_, _, permissions) in sorted(flow_files.columns_by_file_id.items())
    ]
    nodes_by_key = {
        (_model_of(node.get("node_type")), node.get("id")): node for node in snapshot["nodes"]
    }
    for model, slots in NODE_FILE_ACCESS_SLOTS.items():
        for slot in slots:
            file_ids_by_node = flow_files.picked_file_ids_by_node(model, slot)
            for (node_model, node_id), node in nodes_by_key.items():
                if node_model is model:
                    node[slot.pick_field] = sorted(file_ids_by_node.get(node_id, ()))

    nodes_by_id = {node.get("id"): node for node in snapshot["nodes"]}
    for item_model, node_path in _INLINE_SURFACE_ROWS.values():
        for node_id, file_id, *flags in (
            item_model.objects.filter(**{f"{node_path}__graph": graph})
            .order_by("storage_file_id")
            .values_list(node_path, "storage_file_id", *_FLAG_NAMES)
        ):
            inline_surface = (nodes_by_id.get(node_id) or {}).get(_INLINE_SURFACE_KEY)
            if inline_surface is not None:
                inline_surface.setdefault(_INLINE_ROWS_KEY, []).append(
                    {_FILE_KEY: file_id, **dict(zip(_FLAG_NAMES, flags, strict=True))}
                )


def _drop_rows_of_missing_files(snapshot: dict, org_id: int, user) -> list[DroppedFileAccess]:
    """Remove each row and pick whose file is gone or outside `org_id`, in place, and report what the rows allowed.

    Run with the other filtering of a version, so a preview warns as a restore does. A
    gone file `user` could view is named by its path: one in the recycle bin keeps its
    record and rules and is judged as if restored. The others of the flow's rows, and of
    each node's own surface, are told together, by neither name nor number, as are the
    files gone for good. A pick goes with its row, unreported. Without a user nothing is
    named. Three queries at most.
    """
    flow_rows = _flow_rows_of(snapshot)
    inline_rows = list(_inline_rows_of(snapshot["nodes"]))
    picks = list(_picks_of(snapshot["nodes"]))
    file_ids = {
        row.get(_FILE_KEY)
        for row in [*flow_rows, *(row for _, rows in inline_rows for row in rows)]
    } | {file_id for _, _, file_ids in picks for file_id in file_ids}
    existing = set(
        StorageFile.objects.filter(org_id=org_id, pk__in=file_ids).values_list("pk", flat=True)
    )
    missing = file_ids - existing
    named_paths: dict[int, str] = {}
    if missing:
        viewable = _resolver_for_user(user, org_id)._viewable_ids(
            kind_for(_FILE_KIND_CODE), missing, include_binned=True
        )
        if viewable:
            named_paths = dict(
                StorageFile.all_objects.filter(org_id=org_id, pk__in=viewable).values_list(
                    "pk", "path"
                )
            )

    reports: list[DroppedFileAccess] = []

    def report(lost: list[tuple[int, tuple]], dropped: Callable[..., DroppedFileAccess]) -> None:
        """Report the gone rows of one place, each a (file id, allowed flags) pair."""
        for file_id, flags in lost:
            if file_id in named_paths:
                reports.append(dropped(path=named_paths[file_id], flags=flags, file_gone=True))
        if any(file_id not in named_paths for file_id, _ in lost):
            reports.append(dropped(path="", flags=(), file_gone=True, hidden=True))

    # A row allowing nothing loses nothing: its file is gone.
    report(
        [
            (row[_FILE_KEY], flags)
            for row in flow_rows
            if row[_FILE_KEY] in missing and (flags := _flow_row_flags(row))
        ],
        DroppedFileAccess.for_flow_files,
    )
    if FLOW_FILES_KEY in snapshot:
        snapshot[FLOW_FILES_KEY] = [row for row in flow_rows if row[_FILE_KEY] in existing]
    for node, rows in inline_rows:
        report(
            [
                (row.get(_FILE_KEY), flags)
                for row in rows
                if row.get(_FILE_KEY) in missing and (flags := _inline_row_flags(row))
            ],
            partial(DroppedFileAccess, source=_node_name(node)),
        )
        rows[:] = [row for row in rows if row.get(_FILE_KEY) in existing]
    for node, pick_field, file_ids in picks:
        node[pick_field] = [file_id for file_id in file_ids if file_id in existing]
    return reports


def _show_only_viewable_files_of(snapshot: dict, user, org_id: int) -> None:
    """Present the snapshot's file access to `user` as live reads present it, in place, for a version read.

    A row of the Flow files whose file the reader can view carries its id and its current
    path in `reference_names` (a folder's ending with "/"); one they cannot view carries
    null and the file's name. A pick and an own-surface row name a file they cannot view
    by null. A row or pick of a file that is not a live file of `org_id` is left out.
    Without a user, every file reads as one they cannot view.

    Reads the reader's actions in `org_id` (`_resolver_for_user`), then one query for the
    files of the Flow files rows and the picks and one for the files of the own-surface
    rows; each of the two runs only when the snapshot holds such a file.
    """
    resolver = _resolver_for_user(user, org_id)
    flow_rows = _flow_rows_of(snapshot)
    picks = list(_picks_of(snapshot["nodes"]))
    kind = kind_for(_FILE_KIND_CODE)
    # The name the reader is told each live file by: its path when they can view it,
    # else its name; and whether they can view it.
    shown: dict[int, tuple[str, bool]] = {}
    for file_id, path, item_type, name, mask in (
        resolver.with_actions(kind)
        .filter(
            pk__in={row.get(_FILE_KEY) for row in flow_rows}
            | {file_id for _, _, file_ids in picks for file_id in file_ids}
        )
        .values_list("pk", "path", "item_type", kind.name_field, _MASK_ANNOTATION)
    ):
        viewable = mask & Permission.READ == Permission.READ
        shown[file_id] = (_entry_path(path, item_type) if viewable else name, viewable)
    if FLOW_FILES_KEY in snapshot:
        snapshot[FLOW_FILES_KEY] = [
            {
                _FILE_KEY: row[_FILE_KEY] if shown[row[_FILE_KEY]][1] else None,
                "actions": row.get("actions"),
                _REFERENCE_NAMES_KEY: {_FILE_KEY: shown[row[_FILE_KEY]][0]},
            }
            for row in flow_rows
            if row[_FILE_KEY] in shown
        ]
    for node, pick_field, file_ids in picks:
        node[pick_field] = [
            file_id if shown[file_id][1] else None for file_id in file_ids if file_id in shown
        ]
    _show_only_viewable_files(
        [row for _, rows in _inline_rows_of(snapshot["nodes"]) for row in rows], resolver
    )


@dataclass
class _VersionNode:
    """What one snapshot node brings back of file access.

    Attributes:
        picks: By pick field, the storage files of the rows it picks; a pick field the
            snapshot node does not hold is absent.
        inline_rows: Its own surface's rows, each with its file's id.
        surface_ids: The surfaces it lists.
        inline_tool_ids: The python tools its own surface allows.
    """

    name: str
    uuid: str
    model: type[Model] | None
    picks: dict[str, list[int]] = field(default_factory=dict)
    inline_rows: list[_VersionRow] = field(default_factory=list)
    surface_ids: set[int] = field(default_factory=set)
    inline_tool_ids: set[int] = field(default_factory=set)


class VersionFileAccess:
    """The file access a version brings back, read before writing its nodes consumes the snapshot.

    A restore brings it back as a save of the restorer (`VersionFileAccessRestore`): own
    surface rows of files the restorer cannot view stay as they are now. A new flow made
    from the version brings it back as a copy (`FlowFilesCopy`), its nodes' own surface
    rows unchanged (`write_inline_rows`).

    Attributes:
        rows: The Flow files the version holds, as the flow's save carries them; None
            for a snapshot without them.
        nodes: Each snapshot node, by its id in the snapshot.
    """

    def __init__(self, rows: list[dict] | None, nodes: dict[int, _VersionNode]):
        self.rows = rows
        self.nodes = nodes

    @classmethod
    def of(cls, snapshot: dict, org_id: int) -> "VersionFileAccess":
        """Read the filtered snapshot's file access; a row of a file not in `org_id` is left out.

        Two queries: the files of the own surfaces' rows, and which allowed python tools
        use storage.
        """
        inline_rows = list(_inline_rows_of(snapshot["nodes"]))
        files = {
            pk: (path, item_type)
            for pk, path, item_type in StorageFile.objects.filter(
                org_id=org_id,
                pk__in={row.get(_FILE_KEY) for _, rows in inline_rows for row in rows},
            ).values_list("pk", "path", "item_type")
        }
        nodes = {node.get("id"): _version_node(node) for node in snapshot["nodes"]}
        for node, rows in inline_rows:
            nodes[node.get("id")].inline_rows = [
                (row[_FILE_KEY], (*files[row[_FILE_KEY]], *_inline_flags_of(row)))
                for row in rows
                if row.get(_FILE_KEY) in files
            ]
        storage_tools = set(
            PythonCodeTool.objects.filter(
                pk__in={pk for node in nodes.values() for pk in node.inline_tool_ids},
                use_storage=True,
            ).values_list("pk", flat=True)
        )
        for node in nodes.values():
            node.inline_tool_ids &= storage_tools
        rows = [
            {_FILE_KEY: row[_FILE_KEY], "actions": row["actions"]}
            for row in _flow_rows_of(snapshot)
        ]
        return cls(rows if FLOW_FILES_KEY in snapshot else None, nodes)

    def permissions_by_file_id(self) -> dict[int, int]:
        """The version's rows, their permissions by storage file; none for a snapshot without rows."""
        return {row[_FILE_KEY]: flow_file_permissions(row["actions"]) for row in self.rows or ()}

    def picks_of_new_nodes(self, node_mapper: IDMapper) -> list[NodePicksToCopy]:
        """The picks of each node created from the snapshot, by the id it got (`node_mapper`)."""
        return [
            (node.model, new_id, node.picks)
            for snapshot_id, node in self.nodes.items()
            if (new_id := node_mapper.get_or_none(NODE_MAPPING_KEY, snapshot_id)) is not None
        ]

    def write_inline_rows(self, node_mapper: IDMapper) -> None:
        """Give the task and agent nodes created from the snapshot their own surfaces' rows as the version holds them.

        For a new flow made from the version, where they are copied unchanged.
        `node_mapper` maps each snapshot node id to its new node; a node not created gets
        nothing.
        """
        write_own_surface_rows(
            {
                (node.model, new_id): node.inline_rows
                for snapshot_id, node in self.nodes.items()
                if (new_id := node_mapper.get_or_none(NODE_MAPPING_KEY, snapshot_id)) is not None
            }
        )


def write_own_surface_rows(
    rows_by_node: Mapping[tuple[type[Model], int], list[_VersionRow]],
) -> None:
    """Give new task and agent nodes their own surfaces' rows, by (node model, node id).

    The nodes' own surfaces exist and hold no row yet. One query per own-surface row
    model with rows to write, and one to read its surfaces.
    """
    for model, (item_model, node_path) in _INLINE_SURFACE_ROWS.items():
        wanted = {
            node_id: rows
            for (node_model, node_id), rows in rows_by_node.items()
            if node_model is model and rows
        }
        if not wanted:
            continue
        surface_field, node_field = node_path.split("__")
        surface_model = item_model._meta.get_field(surface_field).related_model
        item_model.objects.bulk_create(
            item_model(
                **{surface_field: surface},
                storage_file_id=file_id,
                **dict(zip(_FLAG_NAMES, flags, strict=True)),
            )
            for surface in surface_model.objects.filter(**{f"{node_field}_id__in": list(wanted)})
            for file_id, (_, _, *flags) in wanted[getattr(surface, f"{node_field}_id")]
        )


def _version_node(snapshot_node: dict) -> _VersionNode:
    model = _model_of(snapshot_node.get("node_type"))
    return _VersionNode(
        name=_node_name(snapshot_node),
        uuid=str(snapshot_node.get("uuid") or ""),
        model=model,
        picks={
            slot.pick_field: list(snapshot_node[slot.pick_field])
            for slot in NODE_FILE_ACCESS_SLOTS.get(model, ())
            if isinstance(snapshot_node.get(slot.pick_field), list)
        },
        surface_ids=set(snapshot_node.get("surface_list") or ()),
        inline_tool_ids=_allowed_tool_ids(snapshot_node),
    )


def _flow_rows_of(snapshot: dict) -> list[dict]:
    """The snapshot's rows of the Flow files that name a file; none without the key."""
    rows = snapshot.get(FLOW_FILES_KEY)
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict) and row.get(_FILE_KEY) is not None]


def _flow_row_flags(row: dict) -> tuple:
    """The flags a snapshot row of the Flow files allows, in `FILE_ACCESS_FLAGS` order."""
    actions = row.get("actions") or ()
    return tuple(
        flag
        for flag, action in zip(FILE_ACCESS_FLAGS, FLOW_FILE_ACTIONS, strict=True)
        if action in actions
    )


def _picks_of(snapshot_nodes: list[dict]) -> Iterator[tuple[dict, str, list[int]]]:
    """Each pick field the snapshot nodes hold: the node, the field, the storage files it picks."""
    for node in snapshot_nodes:
        for slot in NODE_FILE_ACCESS_SLOTS.get(_model_of(node.get("node_type")), ()):
            if isinstance(node.get(slot.pick_field), list):
                yield node, slot.pick_field, node[slot.pick_field]


def _inline_rows_of(snapshot_nodes: list[dict]) -> Iterator[tuple[dict, list[dict]]]:
    """Each snapshot node holding its own surface's rows, with those rows."""
    for node in snapshot_nodes:
        inline_surface = node.get(_INLINE_SURFACE_KEY)
        if isinstance(inline_surface, dict) and isinstance(
            inline_surface.get(_INLINE_ROWS_KEY), list
        ):
            yield node, inline_surface[_INLINE_ROWS_KEY]


def _allowed_tool_ids(snapshot_node: dict) -> set[int]:
    """The python tools a snapshot node's own surface allows, as the export serializer writes them."""
    inline_surface = snapshot_node.get(_INLINE_SURFACE_KEY)
    if not isinstance(inline_surface, dict):
        return set()
    connections = (inline_surface.get("tools") or {}).get(EntityType.PYTHON_CODE_TOOL) or []
    return {
        connection["python_tool_id"]
        for connection in connections
        if isinstance(connection, dict)
        and connection.get("mode") == ToolMode.ALLOW
        and connection.get("python_tool_id") is not None
    }


def _model_of(node_type: str | None) -> type[Model] | None:
    """The node model a snapshot node type is stored in; None for a type that no longer exists."""
    relation_name = NODE_RELATIONS.get(node_type)
    return None if relation_name is None else Graph._meta.get_field(relation_name).related_model


def _node_name(snapshot_node: dict) -> str:
    return snapshot_node.get("node_name") or snapshot_node.get("node_type") or ""


def _inline_row_flags(row: dict) -> tuple:
    """The flags an own-surface row of a snapshot allows, in `FILE_ACCESS_FLAGS` order."""
    return tuple(
        flag
        for flag, value in zip(FILE_ACCESS_FLAGS, _inline_flags_of(row), strict=True)
        if value == StorageAccess.ALLOW
    )


def _inline_flags_of(row: dict) -> tuple[str, ...]:
    # A flag that is missing or not a known value reads as unset: it grants nothing.
    return tuple(
        row.get(name) if row.get(name) in StorageAccess.values else StorageAccess.UNSET
        for name in _FLAG_NAMES
    )
