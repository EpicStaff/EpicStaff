"""What the flow editor cannot know itself about a saved flow's file access, for one reader."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from itertools import chain

from django.db.models import Model, Q, QuerySet
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, FILE_ACCESS_FLAGS
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE, kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission
from tables.models import Graph
from tables.services.graph_bulk_save_service.registry import NODE_TYPE_REGISTRY
from tables.services.machine_file_access.ceiling import (
    MachineFileAccessCeiling,
    _covered,
    _paths_by_flag,
)
from tables.services.machine_file_access.compiler import (
    FileAccessRow,
    MachineFileAccessCompiler,
    _entry_path,
)
from tables.services.machine_file_access.flow_cap import effective_rows
from tables.services.machine_file_access.flow_files import (
    FLOW_FILE_ACTIONS,
    NODE_FILE_ACCESS_SLOTS,
    FlowFilesOfRun,
    flow_file_access_row,
    flow_file_actions,
)
from tables.services.machine_file_access.node_lock import NodeFileAccessLock
from tables.services.machine_file_access.rows import _INLINE_SURFACE_ROWS
from tables.services.machine_file_access.stored_rows import StoredSurfaceRowsOfNodes

# The summary's `node_type` of each node model: its graph relation without "_list"
# (`python_node_list` -> `python_node`), the names the flow's save uses.
_NODE_TYPES: dict[type[Model], str] = {
    config.model_class: config.list_key.removesuffix("_list") for config in NODE_TYPE_REGISTRY
}

# A flow file action code, by the flag of a `FileAccessRow` it is (the two share one order).
_ACTION_OF_FLAG: dict[str, str] = dict(
    zip((flag.field_name for flag in FILE_ACCESS_FLAGS), FLOW_FILE_ACTIONS, strict=True)
)

_NodeKey = tuple[type[Model], int]


@dataclass(frozen=True)
class _AskedPath:
    """What the surfaces of an agent or task node the reader may see ask on one file or folder.

    Attributes:
        path: The file or folder as a credential writes it (a folder ends with "/").
        stored_path: The path as `StorageFile` stores it.
        requested_actions: What those surfaces ask on the path, denies applied.
    """

    path: str
    stored_path: str
    requested_actions: tuple[str, ...]


@dataclass(frozen=True)
class _ReaderFile:
    """A storage file as the reader is told of it: its id only when they may view it."""

    file_id: int | None
    reference_name: str | None


class FlowFileAccessSummary:
    """The file access of a saved flow as one reader may be told of it.

    Per row of the flow's Flow files: the actions the reader holds on it (a folder: on the
    folder and everything inside it), and the nodes using it. Per node with file access:
    whether the node lock holds it for the reader, and for an agent or task node, per file
    or folder its surfaces ask for, what they ask and what the flow gives of it.

    Nothing tells where a file or a surface the reader may not see lies:

    - A file the reader cannot view is told by its name only, with no action held. Its
      row is used only by the nodes that picked it (a pick carries no path); no surface
      request is told on it.
    - A surface the reader may not see (none without surfaces READ, nor one whose owner
      agent they cannot view) asks for nothing here.
    - What the flow gives an agent is judged as its run judges it, all its surfaces
      combined (a hidden deny takes away) and capped by the flow's rows, but only the rows
      the reader can view count, and never more than its shown surfaces ask.

    A constant number of queries, whatever the number of nodes and rows: the rows once,
    the nodes once per node model, the picks once per pick field, the surfaces and their
    rows once (shared with the node lock), which surfaces the reader may see, the
    reader's view of the files once, and the ceiling's queries for the rows and the lock.

    Args:
        resolver: The reader's actions in the flow's organization.
        shown_surfaces: The shared surfaces whose content the reader may see; None when
            they may see no surface content.
    """

    def __init__(
        self,
        graph: Graph,
        resolver: EntityPermissionResolver,
        *,
        shown_surfaces: QuerySet | None,
    ):
        self._graph = graph
        self._resolver = resolver
        self._ceiling = MachineFileAccessCeiling(resolver)
        self._shown_surfaces = shown_surfaces
        self._flow_files = FlowFilesOfRun(graph.pk)
        self._surface_rows = StoredSurfaceRowsOfNodes()

    def build(self) -> dict:
        """Return `{"storage_file_permissions": [...], "nodes": [...]}` (the endpoint's body)."""
        nodes = self._nodes()
        self._surface_rows.read(nodes)
        lock = NodeFileAccessLock(self._ceiling, self._flow_files, self._surface_rows)
        for node in nodes:
            lock.expect(node)
        picked_file_ids = {
            _key(node): [
                file_id
                for slot in NODE_FILE_ACCESS_SLOTS.get(type(node), ())
                for file_id in self._flow_files.picked_file_ids(node, slot)
            ]
            for node in nodes
        }
        asked_by_node = self._asked_paths(
            [node for node in nodes if type(node) in _INLINE_SURFACE_ROWS]
        )
        rows = self._flow_files.columns_by_file_id
        files_by_id, file_ids_by_path = self._reader_files(
            rows,
            {asked.stored_path for asked_paths in asked_by_node.values() for asked in asked_paths},
        )
        viewable_rows = {
            file_id: columns
            for file_id, columns in rows.items()
            if files_by_id[file_id].file_id is not None
        }
        requests_by_node = self._surface_file_requests(
            nodes, asked_by_node, file_ids_by_path, viewable_rows.values()
        )
        held = self._ceiling.flags_held_on(
            {path: item_type for path, item_type, _ in viewable_rows.values()}
        )

        node_references = {_key(node): _node_reference(node) for node in nodes}
        used_by: dict[int, list[_NodeKey]] = defaultdict(list)
        for key, file_ids in picked_file_ids.items():
            for file_id in dict.fromkeys(file_ids):
                used_by[file_id].append(key)
        # An agent or task node uses a row through a request that overlaps it: told only on
        # rows the reader can view, as a path compared with a hidden one would locate it.
        for key, requests in requests_by_node.items():
            for file_id, (path, item_type, _) in viewable_rows.items():
                row_path = _entry_path(path, item_type)
                if any(
                    _overlap(request["reference_names"]["storage_file"], row_path)
                    for request in requests
                ):
                    used_by[file_id].append(key)

        storage_file_permissions = []
        for file_id, (path, item_type, permissions) in rows.items():
            shown = files_by_id[file_id]
            held_flags = held.get(path, frozenset()) if file_id in viewable_rows else frozenset()
            storage_file_permissions.append(
                {
                    "storage_file": shown.file_id,
                    "reference_names": {
                        "storage_file": (
                            _entry_path(path, item_type)
                            if file_id in viewable_rows
                            else shown.reference_name
                        )
                    },
                    "actions": flow_file_actions(permissions),
                    "entity_actions_allowed": [
                        action for flag, action in _ACTION_OF_FLAG.items() if flag in held_flags
                    ],
                    "used_by": _ordered_references(
                        node_references[key] for key in used_by[file_id]
                    ),
                }
            )
        storage_file_permissions.sort(
            key=lambda row: (row["reference_names"]["storage_file"] or "", row["storage_file"] or 0)
        )

        summary_nodes = []
        for node in nodes:
            key = _key(node)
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
            "nodes": _ordered_references(summary_nodes),
        }

    def _nodes(self) -> list[Model]:
        """The live nodes of the flow of every model with file access, one query per model."""
        return [
            node
            for model in (*NODE_FILE_ACCESS_SLOTS, *_INLINE_SURFACE_ROWS)
            for node in model._default_manager.filter(graph=self._graph).only("pk", "node_name")
        ]

    def _asked_paths(self, surface_nodes: list[Model]) -> dict[_NodeKey, list[_AskedPath]]:
        """What the surfaces the reader may see ask, per agent or task node, files hidden from them included.

        The node's own surface is shown with surfaces READ; a listed one when it is among
        `shown_surfaces`, one query for all nodes.
        """
        if self._shown_surfaces is None:
            return {}
        listed_surface_ids = set().union(
            *(self._surface_rows.surface_ids(node) for node in surface_nodes)
        )
        shown_surface_ids = (
            set(self._shown_surfaces.filter(pk__in=listed_surface_ids).values_list("pk", flat=True))
            if listed_surface_ids
            else set()
        )
        return {
            _key(node): _asked_paths_of(
                [
                    *(
                        self._surface_rows.rows_of_surface(surface_id)
                        for surface_id in self._surface_rows.surface_ids(node)
                        if surface_id in shown_surface_ids
                    ),
                    self._surface_rows.inline_rows(node),
                ]
            )
            for node in surface_nodes
        }

    def _surface_file_requests(
        self,
        nodes: list[Model],
        asked_by_node: Mapping[_NodeKey, list[_AskedPath]],
        file_ids_by_path: Mapping[str, int],
        viewable_rows: Iterable[tuple[str, str, int]],
    ) -> dict[_NodeKey, list[dict]]:
        """Each agent or task node's `surface_file_requests`: its asked paths the reader can view, with what is given.

        An action is given when the node gets it on the asked path or on something inside
        it, as its run gets it: all its surfaces combined (`StoredSurfaceRowsOfNodes.row_sets`)
        and capped (`effective_rows`), but by the flow's rows the reader can view only.
        """
        flow_rows = [flow_file_access_row(*columns) for columns in viewable_rows]
        requests_by_node = {}
        for node in nodes:
            shown = [
                asked
                for asked in asked_by_node.get(_key(node), ())
                if asked.stored_path in file_ids_by_path
            ]
            if not shown:
                continue
            given_allowed, given_denied = _paths_by_flag(
                effective_rows(self._surface_rows.row_sets(node), flow_rows)
            )
            requests_by_node[_key(node)] = [
                {
                    "storage_file": file_ids_by_path[asked.stored_path],
                    "reference_names": {"storage_file": asked.path},
                    "requested_actions": list(asked.requested_actions),
                    "given_actions": [
                        action
                        for flag, action in _ACTION_OF_FLAG.items()
                        if action in asked.requested_actions
                        and _reached_on_or_inside(
                            asked.path,
                            given_allowed.get(flag, set()),
                            given_denied.get(flag, set()),
                        )
                    ],
                }
                for asked in shown
            ]
        return requests_by_node

    def _reader_files(
        self, rows: Mapping[int, tuple[str, str, int]], request_paths: set[str]
    ) -> tuple[dict[int, _ReaderFile], dict[str, int]]:
        """The rows' files as the reader is told of them, and the ids of the asked paths they may view.

        One query over the organization's live files. A row whose file is not found (gone
        since it was read) is told as a file nobody may view, with no name.

        Returns:
            Each row's file, by storage file id; and the id of each asked path (as stored)
            whose file the reader may view.
        """
        if not rows and not request_paths:
            return {}, {}
        kind = kind_for(_FILE_KIND_CODE)
        found = self._resolver.with_actions(kind).filter(
            Q(pk__in=list(rows)) | Q(path__in=list(request_paths))
        )
        files_by_id: dict[int, _ReaderFile] = dict.fromkeys(rows, _ReaderFile(None, None))
        file_ids_by_path: dict[str, int] = {}
        for file_id, path, name, mask in found.values_list(
            "pk", "path", kind.name_field, _MASK_ANNOTATION
        ):
            viewable = mask & Permission.READ == Permission.READ
            if file_id in files_by_id:
                files_by_id[file_id] = _ReaderFile(file_id if viewable else None, name)
            if viewable and path in request_paths:
                file_ids_by_path[path] = file_id
        return files_by_id, file_ids_by_path


def _asked_paths_of(shown_surface_rows: list[list[FileAccessRow]]) -> list[_AskedPath]:
    """Per path a shown surface row allows something on, what the shown surfaces ask there.

    An action is asked on a path when a shown row on it or covering it allows it and no
    shown row on it or covering it denies it, as the credential reads rows
    (`_paths_by_flag`). A row that only denies asks for nothing of its own: it only takes
    away from the paths it covers. A path covered by a broader asked path asking at least
    the same actions adds nothing and is left out, as is a path left asking nothing.
    """
    stored_paths = {
        _entry_path(path, item_type): path for path, item_type, *_ in chain(*shown_surface_rows)
    }
    allowed, denied = _paths_by_flag(chain(*shown_surface_rows))
    requested_by_path = {}
    for entry in MachineFileAccessCompiler().compile_combined(shown_surface_rows).entries:
        if not entry.allowed_actions:
            continue
        requested = tuple(
            action
            for flag, action in _ACTION_OF_FLAG.items()
            if _reached_on(entry.path, allowed.get(flag, set()), denied.get(flag, set()))
        )
        if requested:
            requested_by_path[entry.path] = requested
    return [
        _AskedPath(path, stored_paths[path], requested)
        for path, requested in requested_by_path.items()
        if not any(
            broader != path
            and _covered(path, {broader})
            and set(requested) <= set(broader_requested)
            for broader, broader_requested in requested_by_path.items()
        )
    ]


def _reached_on(path: str, allowed: set[str], denied: set[str]) -> bool:
    return _covered(path, allowed) and not _covered(path, denied)


def _reached_on_or_inside(path: str, allowed: set[str], denied: set[str]) -> bool:
    # Reached somewhere inside `path` means reached on an allowed path inside it: a deny
    # over that allowed path covers everything inside it too.
    return any(
        _reached_on(witness, allowed, denied)
        for witness in (path, *(other for other in allowed if _covered(other, {path})))
    )


def _overlap(path: str, other: str) -> bool:
    """Whether one of two credential paths covers the other."""
    return _covered(path, {other}) or _covered(other, {path})


def _key(node: Model) -> _NodeKey:
    return type(node), node.pk


def _node_reference(node: Model) -> dict:
    return {"node_type": _NODE_TYPES[type(node)], "id": node.pk, "node_name": node.node_name}


def _ordered_references(references: Iterable[dict]) -> list[dict]:
    return sorted(
        references,
        key=lambda reference: (reference["node_type"], reference["node_name"], reference["id"]),
    )
