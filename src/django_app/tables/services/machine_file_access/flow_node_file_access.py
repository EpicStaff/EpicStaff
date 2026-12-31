"""What the nodes of a saved flow get from Flow files rows: in full, and as one reader may be told of it.

Shared by the flow's file access summary (`FlowFileAccessSummary`) and the preview of a
Flow files change (`FlowFileAccessPreview`), both read at editing time.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from django.db.models import Model, Q
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, FILE_ACCESS_FLAGS
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE, kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission
from src.shared.models.storage_scope import StorageAction
from tables.models import Graph
from tables.services.graph_bulk_save_service.registry import NODE_TYPE_REGISTRY
from tables.services.machine_file_access.file_access_entries import FileAccessRow, entry_path
from tables.services.machine_file_access.file_access_resolution import (
    ResolvedAccess,
    intersect,
    resolve_surfaces,
)
from tables.services.machine_file_access.flow_files import (
    FLOW_FILE_ACTIONS,
    NODE_FILE_ACCESS_SLOTS,
    FlowFilesOfRun,
)
from tables.services.machine_file_access.rows import _INLINE_SURFACE_ROWS, surfaces_shown_to
from tables.services.machine_file_access.stored_rows import StoredSurfaceRowsOfNodes

NodeKey = tuple[type[Model], int]

# The `node_type` of each node model: its graph relation without "_list"
# (`python_node_list` -> `python_node`), the names the flow's save uses.
_NODE_TYPES: dict[type[Model], str] = {
    config.model_class: config.list_key.removesuffix("_list") for config in NODE_TYPE_REGISTRY
}

# A flow file action code, by the storage action it is (the two share one order).
_CODE_OF_ACTION: dict[StorageAction, str] = dict(
    zip((flag.storage_action for flag in FILE_ACCESS_FLAGS), FLOW_FILE_ACTIONS, strict=True)
)


def node_key(node: Model) -> NodeKey:
    return type(node), node.pk


def node_reference(node: Model) -> dict:
    """The node as a response names it: `{node_type, id, node_name}`."""
    return {"node_type": _NODE_TYPES[type(node)], "id": node.pk, "node_name": node.node_name}


def ordered_node_references(references: Iterable[dict]) -> list[dict]:
    """Entries naming a node (`node_reference`), by node type, then name, then id."""
    return sorted(
        references,
        key=lambda reference: (reference["node_type"], reference["node_name"], reference["id"]),
    )


def action_codes(actions: Iterable[StorageAction]) -> list[str]:
    """The flow file action codes of these storage actions, in `FLOW_FILE_ACTIONS` order."""
    actions = set(actions)
    return [code for action, code in _CODE_OF_ACTION.items() if action in actions]


def agent_definition_id(node: Model) -> int | None:
    """The agent a task or agent node runs; None for a code node, which runs none."""
    return node.agent_definition_id if type(node) in _INLINE_SURFACE_ROWS else None


@dataclass(frozen=True)
class ReaderFile:
    """A storage file as the reader is told of it: its id only when they may view it."""

    file_id: int | None
    reference_name: str | None


class FlowNodeFileAccess:
    """What each node of a flow with file access gets from given Flow files rows, for one reader.

    In full (`machines`): every surface of an agent or task node and every row and pick,
    as the node's run reads them. As the reader is shown it (`machines(shown=True)`):
    only the surfaces they are shown (`surfaces_shown_to`), and only the rows and picks
    of files they can view. Where the two differ on an item the reader is told of,
    access they cannot see affects it.

    Reads once for all nodes: the nodes (one query per node model), their surfaces'
    rows (`surface_rows`, which the node lock may share), which surfaces the reader is
    shown (one query), and the reader's view of the files the flow's rows, the surfaces'
    rows and `more_paths` name (one query). The picks are read by `flow_files`, once
    per pick field.

    Args:
        flow_files: The flow's stored Flow files and picks.
        more_paths: Stored paths of more files whose view the caller needs, such as
            those of unsaved rows.
    """

    def __init__(
        self,
        graph: Graph,
        resolver: EntityPermissionResolver,
        flow_files: FlowFilesOfRun,
        surface_rows: StoredSurfaceRowsOfNodes,
        *,
        more_paths: Iterable[str] = (),
    ):
        self._flow_files = flow_files
        self._surface_rows = surface_rows
        self.nodes = _nodes_with_file_access(graph)
        surface_rows.read(self.nodes)
        surface_nodes = [node for node in self.nodes if type(node) in _INLINE_SURFACE_ROWS]
        self._shown_row_sets = surface_rows.shown_row_sets(
            surface_nodes, surfaces_shown_to(resolver)
        )
        surface_paths = {
            path
            for node in surface_nodes
            for rows in surface_rows.row_sets(node)
            for path, *_ in rows
        }
        self.files_by_id, self._file_ids_by_path = _reader_files(
            resolver, flow_files.columns_by_file_id, surface_paths | set(more_paths)
        )
        self._surfaces: dict[tuple[NodeKey, bool], ResolvedAccess] = {}

    def viewable(self, path: str) -> bool:
        """Whether the reader may view the live file at this entry path."""
        return path in self._file_ids_by_path

    def file_id(self, path: str) -> int:
        """The id of the file at a `viewable` entry path."""
        return self._file_ids_by_path[path]

    def shown_rows(self, rows: Iterable[FileAccessRow]) -> list[FileAccessRow]:
        """The rows among these of files the reader may view."""
        return [row for row in rows if self.viewable(entry_path(row[0], row[1]))]

    def surfaces(self, node: Model, *, shown: bool = False) -> ResolvedAccess:
        """A task or agent node's surfaces, resolved and merged: all of them, or as the reader is shown them."""
        key = (node_key(node), shown)
        if key not in self._surfaces:
            row_sets = (
                [self.shown_rows(rows) for rows in self._shown_row_sets.get(node_key(node), ())]
                if shown
                else self._surface_rows.row_sets(node)
            )
            self._surfaces[key] = resolve_surfaces(row_sets)
        return self._surfaces[key]

    def machines(
        self, node: Model, flow: ResolvedAccess, *, shown: bool = False
    ) -> list[ResolvedAccess]:
        """What each machine of `node` gets from the flow whose rows resolve to `flow`.

        An agent or task node has one machine: its surfaces where the flow allows too. A
        code node has one per slot: the flow under the rows it picks, a pick of a row
        `flow` does not hold giving nothing.

        Args:
            flow: The flow's rows, resolved: every row, or (`shown`) the reader's.
            shown: Read the node as the reader is shown it (the class docstring).
        """
        if type(node) in _INLINE_SURFACE_ROWS:
            return [intersect(self.surfaces(node, shown=shown), flow)]
        return [
            slot.picked_access(
                flow,
                [
                    item
                    for item in self._flow_files.picked_items(node, slot)
                    if entry_path(*item) in flow
                ],
            )
            for slot in NODE_FILE_ACCESS_SLOTS[type(node)]
        ]


def _nodes_with_file_access(graph: Graph) -> list[Model]:
    """The live nodes of the flow of every model with file access, one query per model.

    A task or agent node also carries the id of the agent it runs.
    """
    return [
        node
        for model in (*NODE_FILE_ACCESS_SLOTS, *_INLINE_SURFACE_ROWS)
        for node in model._default_manager.filter(graph=graph).only(
            "pk", "node_name", *(("agent_definition",) if model in _INLINE_SURFACE_ROWS else ())
        )
    ]


def _reader_files(
    resolver: EntityPermissionResolver,
    rows: Mapping[int, Sequence],
    stored_paths: set[str],
) -> tuple[dict[int, ReaderFile], dict[str, int]]:
    """The rows' files as the reader is told of them, and the ids of the files they may view by entry path.

    One query over the organization's live files: the rows' files and those at
    `stored_paths`. A row whose file is not found (gone since it was read) is told as
    a file nobody may view, with no name.

    Args:
        rows: The flow's rows, by the storage file each names.
    """
    if not rows and not stored_paths:
        return {}, {}
    kind = kind_for(_FILE_KIND_CODE)
    found = resolver.with_actions(kind).filter(Q(pk__in=list(rows)) | Q(path__in=stored_paths))
    files_by_id: dict[int, ReaderFile] = dict.fromkeys(rows, ReaderFile(None, None))
    file_ids_by_path: dict[str, int] = {}
    for file_id, path, item_type, name, mask in found.values_list(
        "pk", "path", "item_type", kind.name_field, _MASK_ANNOTATION
    ):
        viewable = mask & Permission.READ == Permission.READ
        if file_id in files_by_id:
            files_by_id[file_id] = ReaderFile(file_id if viewable else None, name)
        if viewable:
            file_ids_by_path[entry_path(path, item_type)] = file_id
    return files_by_id, file_ids_by_path
