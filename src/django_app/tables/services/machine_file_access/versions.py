"""File access in flow versions: kept in each snapshot node, brought back by a restore.

A snapshot node of a machine keeps each of its lists under the node's field name
(`storage_access_list`, or `pre_storage_access_list` and `post_storage_access_list`); a
task or agent node keeps its own surface's rows under `inline_surface.storage_items`.
Each row is `{storage_file_id, can_list, can_view, can_edit, can_delete}`. They are added
after the export serializers ran (`_add_to_snapshot`), so an export never holds them.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field

from agents.models.surface_models import StorageAccess, Surface
from django.db.models import Model
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from tables.import_export.constants import NODE_MAPPING_KEY
from tables.import_export.id_mapper import IDMapper
from tables.models import StorageFile
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tables.services.machine_file_access.ceiling import DroppedFileAccess, MachineFileAccessCeiling
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.copying import _FileAccessCopy
from tables.services.machine_file_access.node_lists import _MACHINE_SLOTS, _in_node_lists_of
from tables.services.machine_file_access.rows import (
    _FLAG_NAMES,
    _ROW_COLUMNS,
    _rows_in,
    _rows_of,
    _surface_rows,
)
from tables.services.machine_file_access.surface_rows import _INLINE_SURFACE_ROWS

_FILE_KEY = "storage_file_id"
_INLINE_SURFACE_KEY = "inline_surface"
_INLINE_ROWS_KEY = "storage_items"
_LIST_KEYS = tuple(
    dict.fromkeys(slot.list_field for slots in _MACHINE_SLOTS.values() for slot in slots)
)

_VersionRow = tuple[int, FileAccessRow]


def _add_to_snapshot(graph: Model, snapshot_nodes: list[dict]) -> None:
    """Add the file access of each of `graph`'s nodes to its snapshot entry, in place.

    Every machine slot gets its key, empty without rows. Constant queries: one per node
    model with a list, one for the rows of every list, one per own-surface row model.
    """
    nodes_by_id = {node.get("id"): node for node in snapshot_nodes}
    list_ids_by_node: dict[int, dict[str, int | None]] = {}
    for model, slots in _MACHINE_SLOTS.items():
        list_fields = [slot.list_field for slot in slots]
        for node_id, *list_ids in model._default_manager.filter(graph=graph).values_list(
            "pk", *list_fields
        ):
            list_ids_by_node[node_id] = dict(zip(list_fields, list_ids, strict=True))
    rows_by_list: dict[int, list[dict]] = {}
    for list_id, *row in (
        NodeStorageAccessItem.objects.filter(_in_node_lists_of(graph))
        .order_by("storage_file_id")
        .values_list("access_list_id", _FILE_KEY, *_FLAG_NAMES)
    ):
        rows_by_list.setdefault(list_id, []).append(_snapshot_row(row))
    for node_id, list_ids in list_ids_by_node.items():
        node = nodes_by_id.get(node_id)
        if node is None:
            continue
        for list_field, list_id in list_ids.items():
            node[list_field] = rows_by_list.get(list_id, [])

    for item_model, node_path in _INLINE_SURFACE_ROWS.values():
        for node_id, *row in (
            item_model.objects.filter(**{f"{node_path}__graph": graph})
            .order_by("storage_file_id")
            .values_list(node_path, _FILE_KEY, *_FLAG_NAMES)
        ):
            inline_surface = (nodes_by_id.get(node_id) or {}).get(_INLINE_SURFACE_KEY)
            if inline_surface is not None:
                inline_surface.setdefault(_INLINE_ROWS_KEY, []).append(_snapshot_row(row))


def _drop_rows_of_missing_files(snapshot_nodes: list[dict], org_id: int) -> list[DroppedFileAccess]:
    """Remove each version row whose file is gone or outside `org_id`, in place, and report what it allowed.

    Run with the other filtering of a version, so a preview warns as a restore does. A
    file in the recycle bin is named by its path; one gone for good has none. Two queries
    at most.
    """
    held = list(_rows_held_by(snapshot_nodes))
    file_ids = {row.get(_FILE_KEY) for _, _, rows in held for row in rows}
    existing = set(
        StorageFile.objects.filter(org_id=org_id, pk__in=file_ids).values_list("pk", flat=True)
    )
    missing = file_ids - existing
    binned_paths = (
        dict(
            StorageFile.all_objects.filter(org_id=org_id, pk__in=missing).values_list("pk", "path")
        )
        if missing
        else {}
    )
    dropped = []
    for node, _, rows in held:
        for row in rows:
            allowed = tuple(
                flag
                for flag, value in zip(FILE_ACCESS_FLAGS, _flags_of(row), strict=True)
                if value == StorageAccess.ALLOW
            )
            # A row allowing nothing loses nothing: its file is gone.
            if row.get(_FILE_KEY) in missing and allowed:
                dropped.append(
                    DroppedFileAccess(
                        path=binned_paths.get(row.get(_FILE_KEY), ""),
                        flags=allowed,
                        source=node.get("node_name") or node.get("node_type") or "",
                        file_gone=True,
                    )
                )
        rows[:] = [row for row in rows if row.get(_FILE_KEY) in existing]
    return dropped


@dataclass
class _NodeFileAccess:
    """What one snapshot node brings back: its lists, its own surface's rows, the surfaces it attaches."""

    name: str
    uuid: str = ""
    lists: dict[str, list[_VersionRow]] = field(default_factory=dict)
    inline_rows: list[_VersionRow] = field(default_factory=list)
    surface_ids: set[int] = field(default_factory=set)


class _VersionFileAccess:
    """The file access a version's nodes bring back, read before writing them consumes the snapshot.

    A restore is checked against the restorer (`assert_restore_allowed`), a new flow made
    from a version keeps what its creator may hand out (`keep_held`); both then write it
    onto the nodes created (`write`).
    """

    def __init__(self, nodes: dict[int, _NodeFileAccess]):
        self._nodes = nodes

    @classmethod
    def of(cls, snapshot_nodes: list[dict], org_id: int) -> "_VersionFileAccess":
        """Read the filtered snapshot's file access; a row of a file not in `org_id` is left out. One query."""
        held = list(_rows_held_by(snapshot_nodes))
        file_ids = {row.get(_FILE_KEY) for _, _, rows in held for row in rows}
        files = {
            pk: (path, item_type)
            for pk, path, item_type in StorageFile.objects.filter(
                org_id=org_id, pk__in=file_ids
            ).values_list("pk", "path", "item_type")
        }
        nodes: dict[int, _NodeFileAccess] = {}
        for node in snapshot_nodes:
            nodes[node.get("id")] = _NodeFileAccess(
                name=node.get("node_name") or node.get("node_type") or "",
                uuid=str(node.get("uuid") or ""),
                surface_ids=set(node.get("surface_list") or ()),
            )
        for node, key, rows in held:
            version_rows = [
                (row[_FILE_KEY], (*files[row[_FILE_KEY]], *_flags_of(row)))
                for row in rows
                if row.get(_FILE_KEY) in files
            ]
            if key == _INLINE_SURFACE_KEY:
                nodes[node.get("id")].inline_rows = version_rows
            else:
                nodes[node.get("id")].lists[key] = version_rows
        return cls(nodes)

    def assert_restore_allowed(self, ceiling: MachineFileAccessCeiling, graph: Model) -> None:
        """Require the restorer to pass the ceiling for what restoring into `graph` hands out.

        A restore replaces every node's code, so every allowed flag of the node lists, as
        restored and as the flow holds them now, needs the restorer's action. The rows a
        task or agent node gives its agent, through the surfaces it attaches and its own
        surface, are judged per node as a save of that node is: only flags the same node
        (by uuid) does not allow now need it, so a surface the flow gives one node is
        never handed to another unchecked. One refusal names everything.

        Raises:
            MachineFileAccessDeniedError: The restorer lacks an action; the restore is refused.
        """
        current_list_rows = _rows_of(NodeStorageAccessItem.objects.filter(_in_node_lists_of(graph)))
        current_surface_ids: dict[str, set[int]] = {}
        current_inline_rows: dict[str, list[FileAccessRow]] = {}
        for model, (item_model, node_path) in _INLINE_SURFACE_ROWS.items():
            for uuid, surface_id in model._default_manager.filter(graph=graph).values_list(
                "uuid", "surface_list"
            ):
                surface_ids = current_surface_ids.setdefault(str(uuid), set())
                if surface_id is not None:
                    surface_ids.add(surface_id)
            for uuid, *row in item_model.objects.filter(
                **{f"{node_path}__graph": graph}
            ).values_list(f"{node_path}__uuid", *_ROW_COLUMNS):
                current_inline_rows.setdefault(str(uuid), []).append(tuple(row))
        rows_by_surface = _surface_rows(
            {pk for ids in current_surface_ids.values() for pk in ids}
            | {pk for node in self._nodes.values() for pk in node.surface_ids}
        )
        widened_agent_rows = [
            row
            for node in self._nodes.values()
            for row in _widened(
                before=[
                    *_rows_in(rows_by_surface, current_surface_ids.get(node.uuid, ())),
                    *current_inline_rows.get(node.uuid, ()),
                ],
                after=[
                    *_rows_in(rows_by_surface, node.surface_ids),
                    *(row for _, row in node.inline_rows),
                ],
            )
        ]
        ceiling.assert_holds_all(
            [
                *current_list_rows,
                *(
                    row
                    for node in self._nodes.values()
                    for rows in node.lists.values()
                    for _, row in rows
                ),
                *widened_agent_rows,
            ]
        )

    def keep_held(self, file_access: _FileAccessCopy) -> None:
        """Lower every row to what the creator of a new flow may hand out, as a copy does.

        What is dropped is collected in `file_access.dropped`, named after its node.

        Raises:
            _AttachedSurfacesCopyDeniedError: A surface the nodes attach gives an action
                the creator lacks: a shared surface cannot lose rows for one flow.
        """
        surface_ids = {pk for node in self._nodes.values() for pk in node.surface_ids}
        file_access.assert_may_attach(Surface.objects.filter(pk__in=surface_ids).only("pk", "name"))
        for node in self._nodes.values():
            scoped = file_access.from_source(node.name)
            node.lists = {key: scoped.held_rows(rows) for key, rows in node.lists.items()}
            node.inline_rows = scoped.held_rows(node.inline_rows)

    def write(self, node_mapper: IDMapper) -> None:
        """Give the nodes created from the snapshot their lists and own-surface rows.

        `node_mapper` maps each snapshot node id to its new node; a node not created gets nothing.
        """
        by_new_id = {
            new_id: node
            for snapshot_id, node in self._nodes.items()
            if (new_id := node_mapper.get_or_none(NODE_MAPPING_KEY, snapshot_id)) is not None
        }
        items = []
        for model, slots in _MACHINE_SLOTS.items():
            list_fields = [slot.list_field for slot in slots]
            wanted = [
                new_id
                for new_id, node in by_new_id.items()
                if any(node.lists.get(list_field) for list_field in list_fields)
            ]
            if not wanted:
                continue
            for new_id in model._default_manager.filter(pk__in=wanted).values_list("pk", flat=True):
                for list_field in list_fields:
                    rows = by_new_id[new_id].lists.get(list_field)
                    if not rows:
                        continue
                    access_list = NodeStorageAccessList.objects.create()
                    model._default_manager.filter(pk=new_id).update(**{list_field: access_list})
                    items.extend(
                        NodeStorageAccessItem(access_list=access_list, **_item_fields(version_row))
                        for version_row in rows
                    )
        NodeStorageAccessItem.objects.bulk_create(items)

        for item_model, node_path in _INLINE_SURFACE_ROWS.values():
            surface_field, node_field = node_path.split("__")
            surface_model = item_model._meta.get_field(surface_field).related_model
            wanted = [new_id for new_id, node in by_new_id.items() if node.inline_rows]
            if not wanted:
                continue
            item_model.objects.bulk_create(
                item_model(**{surface_field: surface}, **_item_fields(version_row))
                for surface in surface_model.objects.filter(**{f"{node_field}_id__in": wanted})
                for version_row in by_new_id[getattr(surface, f"{node_field}_id")].inline_rows
            )


def _rows_held_by(snapshot_nodes: list[dict]) -> Iterator[tuple[dict, str, list[dict]]]:
    """Each row list of the snapshot nodes: the node, the key it is under, the rows."""
    for node in snapshot_nodes:
        for key in _LIST_KEYS:
            if isinstance(node.get(key), list):
                yield node, key, node[key]
        inline_surface = node.get(_INLINE_SURFACE_KEY)
        if isinstance(inline_surface, dict) and isinstance(
            inline_surface.get(_INLINE_ROWS_KEY), list
        ):
            yield node, _INLINE_SURFACE_KEY, inline_surface[_INLINE_ROWS_KEY]


def _widened(*, before: list[FileAccessRow], after: list[FileAccessRow]) -> list[FileAccessRow]:
    """The rows of `after` keeping only the flags they allow that no row of `before` allows on the same path."""
    allowed_before: dict[str, set[str]] = {}
    for path, _, *values in before:
        allowed_before.setdefault(path, set()).update(
            name
            for name, value in zip(_FLAG_NAMES, values, strict=True)
            if value == StorageAccess.ALLOW
        )
    widened = []
    for path, item_type, *values in after:
        new_values = [
            StorageAccess.ALLOW
            if value == StorageAccess.ALLOW and name not in allowed_before.get(path, ())
            else StorageAccess.UNSET
            for name, value in zip(_FLAG_NAMES, values, strict=True)
        ]
        if StorageAccess.ALLOW in new_values:
            widened.append((path, item_type, *new_values))
    return widened


def _snapshot_row(row: tuple) -> dict:
    file_id, *flags = row
    return {_FILE_KEY: file_id, **dict(zip(_FLAG_NAMES, flags, strict=True))}


def _flags_of(row: dict) -> tuple[str, ...]:
    # A flag that is missing or not a known value reads as unset: it grants nothing.
    return tuple(
        row.get(name) if row.get(name) in StorageAccess.values else StorageAccess.UNSET
        for name in _FLAG_NAMES
    )


def _item_fields(version_row: _VersionRow) -> dict:
    file_id, (_, _, *flags) = version_row
    return {"storage_file_id": file_id, **dict(zip(_FLAG_NAMES, flags, strict=True))}
