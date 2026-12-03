"""File access rows as the ceiling reads them: stored, about to be saved, or of surfaces."""

from collections.abc import Iterable, Mapping

from agents.models.surface_models import (
    AgentInlineSurfaceStorageItem,
    InlineSurfaceStorageItem,
    StorageAccess,
    SurfaceStorageItem,
)
from django.db.models import Model, QuerySet
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from tables.models.graph_models import AgentNode, TaskNode
from tables.services.machine_file_access.compiler import FileAccessRow, MachineFileAccessCompiler

_FLAG_NAMES = tuple(flag.field_name for flag in FILE_ACCESS_FLAGS)
_ROW_COLUMNS = ("storage_file__path", "storage_file__item_type", *_FLAG_NAMES)

_compiler = MachineFileAccessCompiler()

# The rows of a task or agent node's own (inline) surface: its storage item model and the
# path from a row to the node.
_INLINE_SURFACE_ROWS: dict[type[Model], tuple[type[Model], str]] = {
    TaskNode: (InlineSurfaceStorageItem, "inline_surface__task_node"),
    AgentNode: (AgentInlineSurfaceStorageItem, "agent_inline_surface__agent_node"),
}


def _rows_of(items: QuerySet) -> list[FileAccessRow]:
    """The rows of stored file access items, in one query."""
    return list(items.values_list(*_ROW_COLUMNS))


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


def _assert_fits(rows: list[FileAccessRow]) -> None:
    """Refuse a list being saved that does not fit one credential (`assert_list_fits`)."""
    # NOTE: imported here: the size check reaches the converter, which reaches the
    # surface serializers, which import this package.
    from tables.services.machine_file_access.size import assert_list_fits

    assert_list_fits(_compiler.compile(rows))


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


def _rows_in(
    rows_by_surface: Mapping[int, list[FileAccessRow]], surface_ids: Iterable[int]
) -> list[FileAccessRow]:
    return [row for surface_id in surface_ids for row in rows_by_surface.get(surface_id, ())]
