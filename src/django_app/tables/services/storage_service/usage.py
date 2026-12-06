from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from functools import reduce
from operator import or_

from agents.models import (
    AgentDefinition,
    AgentInlineSurfaceStorageItem,
    InlineSurfaceStorageItem,
    Surface,
    SurfaceStorageItem,
)
from django.db.models import Model, Q, QuerySet
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from tables.models import Graph, StorageFile
from tables.services.machine_file_access.ceiling import _covered, _paths_by_flag
from tables.services.machine_file_access.compiler import _entry_path
from tables.services.machine_file_access.node_lists import _MACHINE_SLOTS
from tables.services.machine_file_access.rows import _INLINE_SURFACE_ROWS

# The path from an inline surface's storage row to its task or agent node.
_NODE_PATHS = dict(_INLINE_SURFACE_ROWS.values())


@dataclass(frozen=True)
class _MachineRows:
    """Where one family of node machines keeps its file access rows.

    Attributes:
        model: The node model.
        machine: The machine the rows belong to; rows of one machine are combined.
        rows: The lookup from the node to its storage rows.
        soft_deleted: Lookups from the node to rows that must be live (`active`).
        of_surfaces: The rows are surface content, which a reader without surfaces
            READ does not see.
        of_shared_surfaces: The rows are those of shared surfaces, which an owner
            agent the reader cannot view hides.
    """

    model: type[Model]
    machine: str
    rows: str
    soft_deleted: tuple[str, ...] = ()
    of_surfaces: bool = False
    of_shared_surfaces: bool = False

    def live_nodes(self, **row_filters) -> QuerySet:
        """The live nodes with a live row matching `row_filters`, read through one join."""
        return self.model._default_manager.filter(
            **{f"{lookup}__active": True for lookup in self.soft_deleted},
            **{f"{self.rows}__{name}": value for name, value in row_filters.items()},
        )


def _surface_rows_of(model: type[Model]) -> tuple[_MachineRows, ...]:
    # A task or agent node's inline surface and its listed surfaces are one machine: the
    # run combines them.
    return tuple(
        _MachineRows(
            model,
            "surfaces",
            f"{surfaces}__storage_items",
            (surfaces, f"{surfaces}__storage_items"),
            of_surfaces=True,
            of_shared_surfaces=surfaces == "surface_list",
        )
        for surfaces in ("inline_surface", "surface_list")
    )


# Every family of machines a flow node owns, with where its rows are: the one source of
# "which nodes reach which files" for the Files page, the delete warning and the flow's
# file summary.
_NODE_MACHINE_ROWS: tuple[_MachineRows, ...] = (
    *(
        _MachineRows(model, slot.list_field, f"{slot.list_field}__storage_items")
        for model, slots in _MACHINE_SLOTS.items()
        for slot in slots
    ),
    *(rows for model in _INLINE_SURFACE_ROWS for rows in _surface_rows_of(model)),
)


@dataclass(frozen=True)
class StorageUsage:
    """Live flows, surfaces and agents holding a link to the rows a delete would bin.

    Each list holds distinct `{"id", "name"}` dicts ordered by name, then id.
    """

    flows: list[dict]
    surfaces: list[dict]
    agents: list[dict]


def find_storage_usage(org_id: int, paths: Iterable[str]) -> StorageUsage:
    """Find what deleting `paths` would unlink, without changing anything.

    Mirrors StorageFileSync.on_soft_delete: a path naming a live file means that
    file only, any other path means the folder row and everything under it. Only live
    rows of `org_id` count. Session outputs are not reported. A flow is reported when a
    live node of it names an affected file in its file access list or owns an inline
    surface naming one; an agent when such a task or agent node runs it.
    The number of queries does not depend on how many paths are given.
    """
    affected_files = _affected_files(org_id, list(paths))
    task_node_links = _inline_surface_links(InlineSurfaceStorageItem, affected_files)
    agent_node_links = _inline_surface_links(AgentInlineSurfaceStorageItem, affected_files)
    return StorageUsage(
        flows=_named(_flows_using(org_id, affected_files)),
        surfaces=_named(
            Surface.objects.filter(
                org_id=org_id,
                pk__in=SurfaceStorageItem.objects.filter(storage_file__in=affected_files).values(
                    "surface_id"
                ),
            )
        ),
        agents=_named(
            AgentDefinition.objects.filter(org_id=org_id).filter(
                Q(pk__in=task_node_links.values("inline_surface__task_node__agent_definition_id"))
                | Q(
                    pk__in=agent_node_links.values(
                        "agent_inline_surface__agent_node__agent_definition_id"
                    )
                )
            )
        ),
    )


def _flows_using(org_id: int, storage_files: QuerySet) -> QuerySet:
    """The live flows of `org_id` whose live nodes reach one of `storage_files`, as one query.

    A node reaches a file when a live row of one of its machines names it: its own file
    access list, or for a task or agent node its inline surface or a surface it lists.
    Any row counts, a row that only denies included: deleting the file deletes that row,
    which can widen what the machine reaches through a folder row above it. So "used
    in flows" on the Files page (the file's info) and the delete warning name such a
    flow, while the flow's file summary (`_flow_storage_access_summary`) lists only
    actions a node can take.
    """
    return Graph.objects.filter(org_id=org_id).filter(
        reduce(
            or_,
            (
                Q(pk__in=rows.live_nodes(storage_file__in=storage_files).values("graph_id"))
                for rows in _NODE_MACHINE_ROWS
            ),
        )
    )


def _inline_surface_links(item_model: type[Model], storage_files: QuerySet) -> QuerySet:
    """The rows of live inline surfaces of live nodes that name one of `storage_files`."""
    node_path = _NODE_PATHS[item_model]
    surface_path = node_path.rpartition("__")[0]
    return item_model.objects.filter(
        storage_file__in=storage_files,
        **{f"{surface_path}__active": True, f"{node_path}__active": True},
    )


def _affected_files(org_id: int, paths: list[str]) -> QuerySet:
    live_files = StorageFile.objects.filter(org_id=org_id)
    clean_paths = {path.rstrip("/") for path in paths}
    live_file_paths = set(
        live_files.filter(path__in=clean_paths, item_type="file").values_list("path", flat=True)
    )
    affected = Q(pk__in=[])
    for path in paths:
        clean_path = path.rstrip("/")
        if not path.endswith("/") and clean_path in live_file_paths:
            affected |= Q(path=clean_path)
        else:
            affected |= Q(path__startswith=clean_path + "/")
    return live_files.filter(affected)


def _named(queryset: QuerySet) -> list[dict]:
    return list(queryset.order_by("name", "id").values("id", "name"))


_FLAG_COLUMNS = tuple(flag.field_name for flag in FILE_ACCESS_FLAGS)
_FILE_COLUMNS = ("storage_file_id", "storage_file__path", "storage_file__item_type")


def _flow_storage_access_summary(graph: Graph, *, shown_surfaces: QuerySet | None) -> list[dict]:
    """Every file and folder the live nodes of `graph` may act on, with each node and its actions.

    One query per machine family (`_NODE_MACHINE_ROWS`): each code node slot, File
    Extractor and Audio node list, and for task and agent nodes their inline surface and
    their listed surfaces. A node's actions on a row's path are what one of its machines
    reaches there with all its rows combined as its credential combines them: a folder
    row covers its contents and a deny wins (`_reachable_flags`); the actions of its
    machines are joined. A node left with no action on a file is not listed, nor a
    file no node acts on. Files come ordered by path, nodes by type, name and id.

    Surface rows the reader may not see in a node's own reads are not shown, as those
    reads do not show them: none without surfaces READ (`SurfaceReadGateMixin`), nor
    those of a surface whose owner agent the reader cannot view
    (`NodeSurfaceService._combined_surface_shown_to`). They still count for the actions
    shown on the other rows' paths: a hidden deny takes an action away, so the summary
    never shows one the node does not have. One more query for which listed surfaces
    the reader may see.

    Args:
        shown_surfaces: The shared surfaces the reader may see; None when the reader
            may see no surface content.

    Returns:
        `[{"storage_file", "path", "item_type", "nodes": [{"node_type", "node_id",
        "node_name", "actions"}]}]`; `actions` uses the flag names (`list`, `view`,
        `edit`, `delete`).
    """
    # (node type, node id, machine) -> the machine's rows, as `FileAccessRow`s with their
    # file id and the listed surface they come from (None for any other row).
    machine_rows: defaultdict = defaultdict(list)
    node_names: dict[tuple[str, int], str] = {}
    files: dict[int, tuple[str, str]] = {}
    for rows in _NODE_MACHINE_ROWS:
        # Rows of one surface machine never reach another machine: without surfaces
        # READ none of them is shown, so none is read.
        if rows.of_surfaces and shown_surfaces is None:
            continue
        node_type = rows.model.__name__
        surface_column = [f"{rows.rows}__surface"] if rows.of_shared_surfaces else []
        found = (
            rows.live_nodes()
            .filter(graph=graph)
            .values_list(
                "pk",
                "node_name",
                *(f"{rows.rows}__{column}" for column in (*_FILE_COLUMNS, *_FLAG_COLUMNS)),
                *surface_column,
            )
        )
        for node_id, node_name, file_id, path, item_type, *values in found:
            if file_id is None:
                continue
            surface_id = values.pop() if surface_column else None
            node_names[(node_type, node_id)] = node_name
            files[file_id] = (path, item_type)
            machine_rows[(node_type, node_id, rows.machine)].append(
                (file_id, (path, item_type, *values), surface_id)
            )
    listed_surface_ids = {
        surface_id
        for rows in machine_rows.values()
        for *_, surface_id in rows
        if surface_id is not None
    }
    shown_surface_ids = (
        set(shown_surfaces.filter(pk__in=listed_surface_ids).values_list("pk", flat=True))
        if listed_surface_ids
        else set()
    )

    actions: defaultdict = defaultdict(lambda: defaultdict(set))
    shown_file_ids: set[int] = set()
    for (node_type, node_id, _machine), rows in machine_rows.items():
        reachable = _reachable_flags([(file_id, row) for file_id, row, _ in rows])
        for file_id, _, surface_id in rows:
            if surface_id is None or surface_id in shown_surface_ids:
                shown_file_ids.add(file_id)
                actions[file_id][(node_type, node_id)] |= reachable[file_id]
    files = {file_id: file for file_id, file in files.items() if file_id in shown_file_ids}

    action_order = [flag.action_name for flag in FILE_ACCESS_FLAGS]
    summary = []
    for file_id, (path, item_type) in sorted(files.items(), key=lambda item: item[1][0]):
        nodes = [
            {
                "node_type": node_type,
                "node_id": node_id,
                "node_name": node_names[(node_type, node_id)],
                "actions": [action for action in action_order if action in node_actions],
            }
            for (node_type, node_id), node_actions in sorted(
                actions[file_id].items(),
                key=lambda item: (item[0][0], node_names[item[0]], item[0][1]),
            )
            if node_actions
        ]
        if nodes:
            summary.append(
                {"storage_file": file_id, "path": path, "item_type": item_type, "nodes": nodes}
            )
    return summary


def _reachable_flags(rows: list[tuple[int, tuple]]) -> dict[int, set[str]]:
    """The actions one machine has on each of its rows' paths, read as its credential reads them.

    A folder row covers its contents and a deny wins over an allow
    (`ceiling._paths_by_flag` and `_covered`, the reading the delegation ceiling uses).
    """
    allowed, denied = _paths_by_flag(row for _, row in rows)
    reachable: dict[int, set[str]] = {}
    for file_id, (path, item_type, *_) in rows:
        entry_path = _entry_path(path, item_type)
        reachable[file_id] = {
            flag.action_name
            for flag in FILE_ACCESS_FLAGS
            if _covered(entry_path, allowed.get(flag.field_name, ()))
            and not _covered(entry_path, denied.get(flag.field_name, ()))
        }
    return reachable
