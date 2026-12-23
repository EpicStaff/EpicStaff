"""File access rows as the ceiling reads them: stored, about to be saved, or of surfaces."""

from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence

from agents.models.surface_models import (
    AgentInlineSurfacePythonTool,
    AgentInlineSurfaceStorageItem,
    InlineSurfacePythonTool,
    InlineSurfaceStorageItem,
    StorageAccess,
    Surface,
    SurfacePythonTool,
    SurfaceStorageItem,
    ToolMode,
)
from django.db.models import Model, Q, QuerySet
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, FILE_ACCESS_FLAGS
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE, kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.entity_permission_mixins import _unowned_or_of_viewable_owner
from tables.models import StorageFile
from tables.models.graph_models import AgentNode, TaskNode
from tables.services.machine_file_access.file_access_entries import FileAccessRow, entry_path
from tables.services.machine_file_access.file_access_resolution import (
    ResolvedAccess,
    differs_at_or_inside,
    resolve_list,
    resolve_surfaces,
    to_entries,
)

_FLAG_NAMES = tuple(flag.field_name for flag in FILE_ACCESS_FLAGS)
_ROW_COLUMNS = ("storage_file__path", "storage_file__item_type", *_FLAG_NAMES)

# The rows of a task or agent node's own (inline) surface: its storage item model and the
# path from a row to the node.
_INLINE_SURFACE_ROWS: dict[type[Model], tuple[type[Model], str]] = {
    TaskNode: (InlineSurfaceStorageItem, "inline_surface__task_node"),
    AgentNode: (AgentInlineSurfaceStorageItem, "agent_inline_surface__agent_node"),
}


# The python tool connections of a task or agent node's own surface; the path from one to
# its node is the one its storage items take (`_INLINE_SURFACE_ROWS`).
_INLINE_TOOL_CONNECTIONS: dict[type[Model], type[Model]] = {
    TaskNode: InlineSurfacePythonTool,
    AgentNode: AgentInlineSurfacePythonTool,
}

# A connection that hands a tool's code the rows of its machine: every allowed one, since a
# tool runs with the files its machine reaches.
_RUNS_WITH_FILES = {"mode": ToolMode.ALLOW}


def _rows_of(items: QuerySet) -> list[FileAccessRow]:
    """The rows of stored file access items, in one query."""
    return list(items.values_list(*_ROW_COLUMNS))


def _rows_of_items(items: Iterable[Model]) -> list[FileAccessRow]:
    """The rows of stored file access items with their `storage_file` loaded, in their order."""
    return [
        (
            item.storage_file.path,
            item.storage_file.item_type,
            *(getattr(item, name) for name in _FLAG_NAMES),
        )
        for item in items
    ]


def _rows_naming_files(
    entries: Iterable[Mapping], files_by_id: Mapping[int, Model]
) -> list[FileAccessRow]:
    """The rows of entries naming their file by id (a combined surface's), of the files in `files_by_id`.

    An entry of a file `files_by_id` does not hold (another organization's) grants nothing.
    """
    return [
        (
            files_by_id[entry["storage_file"]].path,
            files_by_id[entry["storage_file"]].item_type,
            *(entry.get(name, StorageAccess.UNSET) for name in _FLAG_NAMES),
        )
        for entry in entries
        if entry["storage_file"] in files_by_id
    ]


def _rows_of_data(items: Iterable[Mapping]) -> list[FileAccessRow]:
    """The rows of validated items: a `StorageFile` and its flags, an omitted flag unset."""
    return [
        (
            item["storage_file"].path,
            item["storage_file"].item_type,
            *(item.get(name, StorageAccess.UNSET) for name in _FLAG_NAMES),
        )
        for item in items
    ]


def _validated_rows_of(items: Iterable[Model]) -> list[dict]:
    """Stored file access items as a save's validated rows, to write them back unchanged.

    For a row the caller cannot view, which a save keeps as stored whatever it sends
    (`SurfaceStorageItemListSerializer`). A file the item has loaded (a prefetch) is
    used as it is; the others are read in one query, none when all are loaded.
    """
    items = list(items)
    files = {
        item.storage_file_id: item.storage_file
        for item in items
        if type(item).storage_file.is_cached(item) and item.storage_file is not None
    }
    unloaded = {item.storage_file_id for item in items} - files.keys()
    if unloaded:
        files.update(StorageFile._base_manager.in_bulk(unloaded))
    return [
        {
            "storage_file": files[item.storage_file_id],
            **{name: getattr(item, name) for name in _FLAG_NAMES},
        }
        for item in items
        if item.storage_file_id in files
    ]


def _show_only_viewable_files(rows: Iterable[dict], resolver) -> None:
    """Set `storage_file` to None, in place, on each row whose file the reader cannot view.

    For rows a response builds itself; serialized rows do it per row
    (`_HiddenStorageFileReadsAsNullMixin`). The path a row may carry stays (spec 6.4).
    One query; no rows, no query.

    Args:
        resolver: The reader's `EntityPermissionResolver`.
    """
    rows = list(rows)
    viewable = resolver._viewable_ids(
        kind_for(_FILE_KIND_CODE), [row["storage_file"] for row in rows]
    )
    for row in rows:
        if row["storage_file"] not in viewable:
            row["storage_file"] = None


def resolved_storage_items_shown_to(
    storage_items_by_surface: Sequence[Sequence[Mapping]],
    resolver: EntityPermissionResolver,
    *,
    hidden_storage_items_by_surface: Sequence[Sequence[Mapping]] = (),
) -> list[dict]:
    """What surfaces give together on each file a row of them names, as a reader is shown it.

    Each surface is resolved alone, then merged (`resolve_surfaces`), on the live files
    of the reader's organization: a row of another file gives nothing and is left out.
    Per file a row of the shown surfaces names, in the order the rows first name it:
    `storage_file` and its four flags, each allow, deny or unset after resolution over
    every row of every surface, hidden ones included, and `affected_by_hidden`: whether
    the hidden surfaces or rows of files the reader cannot view change a flag on the
    file or, for a folder, on anything inside it (`differs_at_or_inside`). A file the
    reader cannot view reads as a null `storage_file`. One query, which also holds the
    reader's actions on each file; no shown rows, no query.

    Args:
        storage_items_by_surface: Each shown surface's rows as its read serializer
            renders them.
        hidden_storage_items_by_surface: Each hidden surface's rows, in the same shape.
    """
    file_ids = list(
        dict.fromkeys(item["storage_file"] for items in storage_items_by_surface for item in items)
    )
    if not file_ids:
        return []
    hidden_file_ids = {
        item["storage_file"] for items in hidden_storage_items_by_surface for item in items
    }
    files_by_id = (
        resolver.with_actions(kind_for(_FILE_KIND_CODE))
        .filter(pk__in=[*file_ids, *hidden_file_ids])
        .in_bulk()
    )
    viewable_files_by_id = {
        file_id: file
        for file_id, file in files_by_id.items()
        if getattr(file, _MASK_ANNOTATION) & Permission.READ == Permission.READ
    }
    merged = resolve_surfaces(
        _rows_naming_files(items, files_by_id)
        for items in [*storage_items_by_surface, *hidden_storage_items_by_surface]
    )
    shown = resolve_surfaces(
        _rows_naming_files(items, viewable_files_by_id) for items in storage_items_by_surface
    )
    items = []
    for file_id in file_ids:
        file = files_by_id.get(file_id)
        if file is None:
            continue
        path = entry_path(file.path, file.item_type)
        items.append(
            {
                "storage_file": file_id if file_id in viewable_files_by_id else None,
                **{
                    flag.field_name: merged[path].values[flag.storage_action]
                    for flag in FILE_ACCESS_FLAGS
                },
                "affected_by_hidden": differs_at_or_inside(
                    merged, shown, path, (flag.storage_action for flag in FILE_ACCESS_FLAGS)
                ),
            }
        )
    return items


def shown_surfaces_filter(resolver: EntityPermissionResolver) -> Q:
    """The filter for the shared surfaces whose content the principal may see: of no agent, or of one they can view."""
    return _unowned_or_of_viewable_owner(resolver, "agent", "owner_agent")


def surfaces_shown_to(resolver: EntityPermissionResolver) -> QuerySet | None:
    """The shared surfaces whose content the principal is shown; None when they are shown no surface content.

    Without surfaces READ they are shown no surface, a node's own surface included; with
    it, a node's own surface and the shared surfaces of `shown_surfaces_filter`. No query.
    """
    if not resolver.passes_resource_type_gate(ResourceType.SURFACES, Permission.READ):
        return None
    return Surface.objects.filter(shown_surfaces_filter(resolver))


def shown_row_sets[Key: Hashable](
    shown_surfaces: QuerySet | None,
    surfaces_by_key: Mapping[Key, tuple[Iterable[int], Sequence[FileAccessRow]]],
    rows_of_surface: Callable[[int], Sequence[FileAccessRow]],
) -> dict[Key, list[Sequence[FileAccessRow]]]:
    """The rows of each surface of task or agent nodes that a person is shown, by node.

    A node's own surface is shown whenever any surface content is; a listed one when it
    is among `shown_surfaces` (`surfaces_shown_to`). One query for all the nodes; none
    when they list no surface. No entry at all when no surface content is shown.

    Args:
        surfaces_by_key: Each node's listed surface ids and own surface rows.
        rows_of_surface: The rows of a listed surface, by id.
    """
    if shown_surfaces is None:
        return {}
    listed_surface_ids = set().union(*(set(ids) for ids, _ in surfaces_by_key.values()))
    shown_surface_ids = (
        set(shown_surfaces.filter(pk__in=listed_surface_ids).values_list("pk", flat=True))
        if listed_surface_ids
        else set()
    )
    return {
        key: [
            *(
                rows_of_surface(surface_id)
                for surface_id in surface_ids
                if surface_id in shown_surface_ids
            ),
            own_rows,
        ]
        for key, (surface_ids, own_rows) in surfaces_by_key.items()
    }


def _assert_fits(access: ResolvedAccess) -> None:
    """Refuse a list being saved whose resolved result does not fit one credential (`assert_list_fits`).

    Measured on the entries the result becomes (`to_entries`), so a row that closes an
    item inside an open folder counts as the Deny it becomes.
    """
    # NOTE: imported here: the size check reaches the converter, which reaches the
    # surface serializers, which import this package.
    from tables.services.machine_file_access.size import assert_list_fits

    assert_list_fits(to_entries(access))


def _surface_rows(
    surface_ids: Iterable[int], *, include_binned: bool = False
) -> dict[int, list[FileAccessRow]]:
    """The rows of each of these surfaces, by surface id, in one query; no ids, no query.

    Args:
        include_binned: Also the rows of surfaces in the recycle bin, which a restore
            brings back with them.
    """
    surface_ids = set(surface_ids)
    if not surface_ids:
        return {}
    manager = SurfaceStorageItem.all_objects if include_binned else SurfaceStorageItem.objects
    rows: dict[int, list[FileAccessRow]] = {}
    for surface_id, *row in manager.filter(surface_id__in=surface_ids).values_list(
        "surface_id", *_ROW_COLUMNS
    ):
        rows.setdefault(surface_id, []).append(tuple(row))
    return rows


def _storage_tools_by_surface(
    surface_ids: Iterable[int], *, include_binned: bool = False
) -> dict[int, set[int]]:
    """The python tools each of these live surfaces allows, by surface id, in one query; no ids, no query.

    Args:
        include_binned: Also the connections of surfaces in the recycle bin, which a
            restore brings back with them.
    """
    surface_ids = set(surface_ids)
    if not surface_ids:
        return {}
    manager = SurfacePythonTool.all_objects if include_binned else SurfacePythonTool.objects
    tools: dict[int, set[int]] = {}
    for surface_id, tool_id in manager.filter(
        surface_id__in=surface_ids, **_RUNS_WITH_FILES
    ).values_list("surface_id", "python_tool_id"):
        tools.setdefault(surface_id, set()).add(tool_id)
    return tools


def _storage_tools_by_node(
    model: type[Model], node_ids: Iterable[int], *, include_binned: bool = False
) -> dict[int, set[int]]:
    """The python tools the own surface of each of these task or agent nodes allows, by node id, in one query.

    Args:
        include_binned: Also the connections of nodes in the recycle bin.
    """
    _, node_path = _INLINE_SURFACE_ROWS[model]
    connections = _INLINE_TOOL_CONNECTIONS[model]
    manager = connections.all_objects if include_binned else connections.objects
    tools: dict[int, set[int]] = {}
    for node_id, tool_id in manager.filter(
        **{f"{node_path}__in": set(node_ids)}, **_RUNS_WITH_FILES
    ).values_list(node_path, "python_tool_id"):
        tools.setdefault(node_id, set()).add(tool_id)
    return tools


def _storage_tools_of_data(python_tools: Iterable[Mapping]) -> set[int]:
    """The tools that validated python tool connections allow; each runs with its machine's files."""
    return {item["python_tool"].pk for item in python_tools if item["mode"] == ToolMode.ALLOW}


def _tools_in(tools_by_key: Mapping, keys: Iterable) -> set[int]:
    return set().union(*(tools_by_key.get(key, ()) for key in keys))


def _attached_anew(
    rows_by_surface: Mapping, before_ids: Iterable, after_ids: Iterable
) -> list[tuple[ResolvedAccess, ResolvedAccess]]:
    """Each surface a machine combines after a change and not before, as a list change: all it allows is new."""
    before_ids = set(before_ids)
    return [
        ({}, resolve_list(rows_by_surface.get(surface_id, ())))
        for surface_id in after_ids
        if surface_id not in before_ids
    ]


def _detached(
    rows_by_surface: Mapping, before_ids: Iterable, after_ids: Iterable
) -> list[tuple[ResolvedAccess, ResolvedAccess]]:
    """Each surface a machine combines before a change and not after, as a list change: it gives up every deny."""
    after_ids = set(after_ids)
    return [
        (resolve_list(rows_by_surface.get(surface_id, ())), {})
        for surface_id in dict.fromkeys(before_ids)
        if surface_id not in after_ids
    ]


def _rows_in(
    rows_by_surface: Mapping[int, list[FileAccessRow]], surface_ids: Iterable[int]
) -> list[list[FileAccessRow]]:
    """The rows of each of these surfaces, a list per surface, as `resolve_surfaces` takes them."""
    return [list(rows_by_surface.get(surface_id, ())) for surface_id in surface_ids]
