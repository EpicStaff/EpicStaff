"""File access in flow versions: kept in each snapshot node, brought back by a restore.

A snapshot node of a machine keeps each of its lists under the node's field name
(`storage_access_list`, or `pre_storage_access_list` and `post_storage_access_list`); a
task or agent node keeps its own surface's rows under `inline_surface.storage_items`.
Each row is `{storage_file, can_list, can_view, can_edit, can_delete}`, the key a node's
row has on the wire; versions saved before hold `storage_file_id` instead, and every read
here takes either (`_file_id_of`), so they need no migration. They are added after the
export serializers ran (`_add_to_snapshot`), so an export never holds them.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field

from agents.models.surface_models import StorageAccess, Surface, ToolMode
from django.db.models import Model
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from tables.import_export.constants import NODE_MAPPING_KEY
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.strategies.nodes.node_maps import NODE_RELATIONS
from tables.models import Graph, PythonCodeTool, StorageFile
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tables.services.machine_file_access.ceiling import (
    DroppedFileAccess,
    MachineFileAccessCeiling,
    _judged_change,
    _resolver_for_user,
)
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.copying import _FileAccessCopy
from tables.services.machine_file_access.node_lists import (
    _MACHINE_SLOTS,
    PYTHON_CODE_STEERING_FIELDS,
    _in_node_lists_of,
    _MachineSlot,
    _python_code_changed,
)
from tables.services.machine_file_access.rows import (
    _FLAG_NAMES,
    _INLINE_SURFACE_ROWS,
    _INLINE_TOOL_CONNECTIONS,
    _ROW_COLUMNS,
    _RUNS_WITH_FILES,
    _attached_anew,
    _rows_in,
    _show_only_viewable_files,
    _storage_tools_by_surface,
    _surface_rows,
    _tools_in,
)

_FILE_KEY = "storage_file"
# The key of a row in a version saved before rows used the wire key.
_EARLIER_FILE_KEY = "storage_file_id"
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
        .values_list("access_list_id", "storage_file_id", *_FLAG_NAMES)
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
            .values_list(node_path, "storage_file_id", *_FLAG_NAMES)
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
    file_ids = {_file_id_of(row) for _, _, rows in held for row in rows}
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
            if _file_id_of(row) in missing and allowed:
                dropped.append(
                    DroppedFileAccess(
                        path=binned_paths.get(_file_id_of(row), ""),
                        flags=allowed,
                        source=node.get("node_name") or node.get("node_type") or "",
                        file_gone=True,
                    )
                )
        rows[:] = [row for row in rows if _file_id_of(row) in existing]
    return dropped


@dataclass
class _NodeFileAccess:
    """What one snapshot node brings back: its lists, its own surface's rows, the surfaces it attaches."""

    name: str
    uuid: str = ""
    model: type[Model] | None = None
    snapshot: dict = field(default_factory=dict)
    lists: dict[str, list[_VersionRow]] = field(default_factory=dict)
    inline_rows: list[_VersionRow] = field(default_factory=list)
    surface_ids: set[int] = field(default_factory=set)
    inline_tool_ids: set[int] = field(default_factory=set)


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
        file_ids = {_file_id_of(row) for _, _, rows in held for row in rows}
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
                model=_model_of(node.get("node_type")),
                snapshot=dict(node),
                surface_ids=set(node.get("surface_list") or ()),
                inline_tool_ids=_allowed_tool_ids(node),
            )
        for node, key, rows in held:
            version_rows = [
                (_file_id_of(row), (*files[_file_id_of(row)], *_flags_of(row)))
                for row in rows
                if _file_id_of(row) in files
            ]
            if key == _INLINE_SURFACE_KEY:
                nodes[node.get("id")].inline_rows = version_rows
            else:
                nodes[node.get("id")].lists[key] = version_rows
        return cls(nodes)

    def assert_restore_allowed(self, ceiling: MachineFileAccessCeiling, graph: Model) -> None:
        """Require the restorer to pass the ceiling for what restoring into `graph` hands out.

        Judged per machine as a save of that node is, against the node of the flow with
        the same type and uuid (a restore keeps uuids): a list of a new node, or of a node whose
        code or steering fields the restore changes, needs every action it allows; any
        other list, and the rows a task or agent node gives its agent, need only what
        they newly make reachable. What the restore removes needs nothing. One refusal
        names everything.

        Raises:
            MachineFileAccessDeniedError: The restorer lacks an action; the restore is refused.
        """
        refusal = ceiling._refusal_of_each(
            [*self._list_changes(graph), *self._agent_changes(graph)]
        )
        if refusal is not None:
            raise refusal

    def _list_changes(
        self, graph: Model
    ) -> Iterator[tuple[list[FileAccessRow], list[FileAccessRow]]]:
        """Each restored node list as (before, after); before is empty when every row needs the action."""
        current_by_key: dict[tuple[type[Model], str], Model] = {}
        for model, slots in _MACHINE_SLOTS.items():
            code_fields = [code_field for slot in slots for code_field in slot.code_fields]
            for node in model._default_manager.filter(graph=graph).select_related(*code_fields):
                current_by_key[(model, str(node.uuid))] = node
        rows_by_list: dict[int, list[FileAccessRow]] = {}
        for list_id, *row in NodeStorageAccessItem.objects.filter(
            _in_node_lists_of(graph)
        ).values_list("access_list_id", *_ROW_COLUMNS):
            rows_by_list.setdefault(list_id, []).append(tuple(row))
        for node in self._nodes.values():
            current = current_by_key.get((node.model, node.uuid))
            slots = {slot.list_field: slot for slot in _MACHINE_SLOTS.get(type(current), ())}
            for list_field, rows in node.lists.items():
                after = [row for _, row in rows]
                slot = slots.get(list_field)
                if slot is None or _restore_changes_code(current, node.snapshot, slot):
                    yield [], after
                else:
                    yield rows_by_list.get(getattr(current, f"{list_field}_id"), []), after

    def _agent_changes(
        self, graph: Model
    ) -> Iterator[tuple[list[FileAccessRow], list[FileAccessRow]]]:
        """Each restored task or agent node's surfaces and own-surface rows as (before, after).

        A tool using storage the restore newly allows on the node, through its own
        surface or a surface it attaches, makes every row after new, as a save of the
        node does (`_judged_change`); its own surface's rows and each surface it newly
        attaches are judged on their own too. Constant queries.
        """
        current_surface_ids: dict[tuple[type[Model], str], set[int]] = {}
        current_inline_rows: dict[tuple[type[Model], str], list[FileAccessRow]] = {}
        current_inline_tools: dict[tuple[type[Model], str], set[int]] = {}
        for model, (item_model, node_path) in _INLINE_SURFACE_ROWS.items():
            for uuid, tool_id in (
                _INLINE_TOOL_CONNECTIONS[model]
                .objects.filter(**{f"{node_path}__graph": graph}, **_RUNS_WITH_FILES)
                .values_list(f"{node_path}__uuid", "python_tool_id")
            ):
                current_inline_tools.setdefault((model, str(uuid)), set()).add(tool_id)
            for uuid, surface_id in model._default_manager.filter(graph=graph).values_list(
                "uuid", "surface_list"
            ):
                surface_ids = current_surface_ids.setdefault((model, str(uuid)), set())
                if surface_id is not None:
                    surface_ids.add(surface_id)
            for uuid, *row in item_model.objects.filter(
                **{f"{node_path}__graph": graph}
            ).values_list(f"{node_path}__uuid", *_ROW_COLUMNS):
                current_inline_rows.setdefault((model, str(uuid)), []).append(tuple(row))
        every_surface_id = {pk for ids in current_surface_ids.values() for pk in ids} | {
            pk for node in self._nodes.values() for pk in node.surface_ids
        }
        rows_by_surface = _surface_rows(every_surface_id)
        tools_by_surface = _storage_tools_by_surface(every_surface_id)
        restored_storage_tools = set(
            PythonCodeTool.objects.filter(
                pk__in={pk for node in self._nodes.values() for pk in node.inline_tool_ids},
                use_storage=True,
            ).values_list("pk", flat=True)
        )
        for node in self._nodes.values():
            key = (node.model, node.uuid)
            inline_before = current_inline_rows.get(key, [])
            inline_after = [row for _, row in node.inline_rows]
            surface_ids_before = current_surface_ids.get(key, set())
            before = [*_rows_in(rows_by_surface, surface_ids_before), *inline_before]
            after = [*_rows_in(rows_by_surface, node.surface_ids), *inline_after]
            tools_before = current_inline_tools.get(key, set()) | _tools_in(
                tools_by_surface, surface_ids_before
            )
            tools_after = (node.inline_tool_ids & restored_storage_tools) | _tools_in(
                tools_by_surface, node.surface_ids
            )
            if before or after:
                yield _judged_change(before, after, code_runs_anew=bool(tools_after - tools_before))
                # Each list the restore writes or attaches, judged on its own too, as a save
                # of the node judges it (`MachineFileAccessCeiling._assert_may_change`).
                yield inline_before, inline_after
                yield from _attached_anew(rows_by_surface, surface_ids_before, node.surface_ids)

    def keep_held(self, file_access: _FileAccessCopy) -> None:
        """Lower every row to what the creator of a new flow may hand out, as a copy does.

        What is dropped is collected in `file_access.dropped`, named after its node. The
        ceiling's queries run once for every node.

        Raises:
            _AttachedSurfacesCopyDeniedError: A surface the nodes attach gives an action
                the creator lacks: a shared surface cannot lose rows for one flow.
        """
        surface_ids = {pk for node in self._nodes.values() for pk in node.surface_ids}
        file_access.assert_may_attach(Surface.objects.filter(pk__in=surface_ids).only("pk", "name"))
        # None stands for the node's own surface.
        targets: list[tuple[_NodeFileAccess, str | None]] = []
        groups: list[tuple[str, list[_VersionRow]]] = []
        for node in self._nodes.values():
            for list_field, rows in node.lists.items():
                targets.append((node, list_field))
                groups.append((node.name, rows))
            targets.append((node, None))
            groups.append((node.name, node.inline_rows))
        for (node, list_field), rows in zip(
            targets, file_access._held_rows_each(groups), strict=True
        ):
            if list_field is None:
                node.inline_rows = rows
            else:
                node.lists[list_field] = rows

    def write(self, node_mapper: IDMapper) -> None:
        """Give the nodes created from the snapshot their lists and own-surface rows.

        `node_mapper` maps each snapshot node id to its new node; a node not created gets nothing.
        """
        by_new_id = {
            new_id: node
            for snapshot_id, node in self._nodes.items()
            if (new_id := node_mapper.get_or_none(NODE_MAPPING_KEY, snapshot_id)) is not None
        }
        # The nodes are new, so a list field no restored row names stays empty when
        # every list field of the model is written below.
        pending: list[tuple[Model, str, list[_VersionRow]]] = []
        for model, slots in _MACHINE_SLOTS.items():
            list_fields = [slot.list_field for slot in slots]
            wanted = [
                new_id
                for new_id, node in by_new_id.items()
                if any(node.lists.get(list_field) for list_field in list_fields)
            ]
            if not wanted:
                continue
            for created in model._default_manager.filter(pk__in=wanted).only("pk", *list_fields):
                pending.extend(
                    (created, list_field, by_new_id[created.pk].lists[list_field])
                    for list_field in list_fields
                    if by_new_id[created.pk].lists.get(list_field)
                )
        access_lists = NodeStorageAccessList.objects.bulk_create(
            [NodeStorageAccessList() for _ in pending]
        )
        items = []
        nodes_by_model: dict[type[Model], dict[int, Model]] = {}
        for (created, list_field, rows), access_list in zip(pending, access_lists, strict=True):
            setattr(created, list_field, access_list)
            nodes_by_model.setdefault(type(created), {})[created.pk] = created
            items.extend(
                NodeStorageAccessItem(access_list=access_list, **_item_fields(version_row))
                for version_row in rows
            )
        NodeStorageAccessItem.objects.bulk_create(items)
        for model, created_nodes in nodes_by_model.items():
            model._default_manager.bulk_update(
                created_nodes.values(), [slot.list_field for slot in _MACHINE_SLOTS[model]]
            )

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


def _restore_changes_code(current: Model, snapshot: dict, slot: _MachineSlot) -> bool:
    """Whether restoring `snapshot` over `current` changes what the slot's code runs, as an edit compares it.

    Fails closed: a steering field or a code missing a field an edit compares counts as changed.
    """
    for field_name in slot.steering_fields:
        if field_name not in snapshot or snapshot[field_name] != getattr(current, field_name):
            return True
    for field_name in slot.code_fields:
        restored, stored = snapshot.get(field_name), getattr(current, field_name)
        if restored is None and stored is None:
            continue
        if not isinstance(restored, dict) or any(
            name not in restored for name in PYTHON_CODE_STEERING_FIELDS
        ):
            return True
        if _python_code_changed(stored, restored):
            return True
    return False


def _snapshot_row(row: tuple) -> dict:
    file_id, *flags = row
    return {_FILE_KEY: file_id, **dict(zip(_FLAG_NAMES, flags, strict=True))}


def _file_id_of(row: dict) -> int | None:
    """The file a version row names, under its key now or the one earlier versions used."""
    return row[_FILE_KEY] if _FILE_KEY in row else row.get(_EARLIER_FILE_KEY)


def _show_only_viewable_files_of(snapshot_nodes: list[dict], user, org_id: int) -> None:
    """Make each row of the snapshot nodes name its file under `storage_file`, null when `user` cannot view it.

    In place, for a version preview; without a user every file reads as null. One query
    for every row.
    """
    rows = [row for _, _, held_rows in _rows_held_by(snapshot_nodes) for row in held_rows]
    for row in rows:
        row[_FILE_KEY] = _file_id_of(row)
        row.pop(_EARLIER_FILE_KEY, None)
    _show_only_viewable_files(rows, _resolver_for_user(user, org_id))


def _flags_of(row: dict) -> tuple[str, ...]:
    # A flag that is missing or not a known value reads as unset: it grants nothing.
    return tuple(
        row.get(name) if row.get(name) in StorageAccess.values else StorageAccess.UNSET
        for name in _FLAG_NAMES
    )


def _item_fields(version_row: _VersionRow) -> dict:
    file_id, (_, _, *flags) = version_row
    return {"storage_file_id": file_id, **dict(zip(_FLAG_NAMES, flags, strict=True))}
