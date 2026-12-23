"""Restoring a flow version's file access: a save of the flow by the restorer."""

from collections.abc import Collection, Mapping
from contextlib import nullcontext

from django.db.models import Model
from tables.import_export.constants import NODE_MAPPING_KEY
from tables.import_export.id_mapper import IDMapper
from tables.models import Graph
from tables.services.graph_bulk_save_service.registry import NODE_TYPE_REGISTRY
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.flow_file_pick_save import FlowFilePickSave
from tables.services.machine_file_access.flow_file_save import FlowFileSave
from tables.services.machine_file_access.flow_files import (
    NODE_FILE_ACCESS_SLOTS,
    FlowFilesOfRun,
    add_picks,
)
from tables.services.machine_file_access.node_lock import (
    NODE_FIELDS_FREE_OF_THE_LOCK,
    NodeFileAccessLock,
)
from tables.services.machine_file_access.rows import (
    _INLINE_SURFACE_ROWS,
    _storage_tools_by_node,
    _storage_tools_by_surface,
    _surface_rows,
)
from tables.services.machine_file_access.stored_rows import StoredSurfaceRowsOfNodes
from tables.services.machine_file_access.surface_rows import (
    NodeSurfaces,
    _assert_node_surfaces_may_change,
)
from tables.services.machine_file_access.versions import (
    VersionFileAccess,
    _VersionNode,
    _VersionRow,
    write_own_surface_rows,
)

# The serializer of each node model: a node a restore brings back is compared as its save
# compares it.
_NODE_SERIALIZERS = {config.model_class: config.serializer_class for config in NODE_TYPE_REGISTRY}


class VersionFileAccessRestore:
    """The file access a version brings back into its flow, judged as a save of the flow by the restorer.

    With the flow bulk save's machinery, in its order, under the flow's save lock: first
    the Flow files (`FlowFileSave`): what they newly allow, by a tick or by a removed row
    that closed its item, needs the restorer's action, and a row whose file they cannot
    view stays as it is now, whatever the version holds. Then each node the version brings
    back, against the node of the flow with the same model and uuid (a restore keeps
    uuids), or none:

    - a pick it adds needs every action the node newly gets through it, at and under the
      row (`FlowFilePickSave`); a pick of a file the restorer cannot view stays as it is now;
    - a task or agent node's own surface gets the version's rows of files the restorer
      can view and keeps its rows of files they cannot view as they are now, as a save of
      it does (`SurfaceStorageItemListSerializer`); when that, its surfaces or its storage
      tools change, the restorer must hold every action it newly gets in the flow
      (`_assert_node_surfaces_may_change`, the save's own check);
    - a node locked for the restorer (`NodeFileAccessLock`) may come back only as it is
      now, but for its position and connections.

    A node of the flow the version does not hold is deleted, which the lock allows. A
    snapshot without Flow files leaves the flow's rows as they are, and a node without a
    pick field its picks of that field.

    Args:
        ceiling: The restorer's delegation ceiling.
    """

    def __init__(self, graph: Graph, version: VersionFileAccess, ceiling: MachineFileAccessCeiling):
        self._graph = graph
        self._version = version
        self._ceiling = ceiling
        # The flow's rows and picks, read once the restore has stored its Flow files.
        self._flow_files = FlowFilesOfRun(graph.pk)
        self._surface_rows = StoredSurfaceRowsOfNodes()
        self._lock = NodeFileAccessLock(ceiling, self._flow_files, self._surface_rows)
        self._pick_save = FlowFilePickSave(graph.pk, ceiling)
        # By snapshot node id: the rows each restored node picks, by pick field, and the
        # rows of its own surface.
        self._row_ids_after: dict[int, dict[str, frozenset[int]]] = {}
        self._own_rows_after: dict[int, list[_VersionRow]] = {}
        # The stored node each snapshot node replaces, by snapshot node id.
        self._replaced: dict[int, Model] = {}

    def check_before_nodes_are_written(self) -> None:
        """Check and store the version's Flow files, then check what it brings back of each node.

        Call it under the flow's save lock, before the restore deletes the flow's nodes.

        Raises:
            FlowFilesChangeDeniedError: The restorer lacks an action a changed row needs.
            FlowFilePickDeniedError: The restorer lacks an action a new pick gives.
            NodeSurfacesDeniedError: The restorer lacks an action a task or agent node
                whose surfaces change newly gets in the flow.
            NodeLockedError: The restore is refused a grant on a node locked for the restorer.
            MachineFileAccessTooLargeError: A slot's picks, or a node's own surface, do not
                fit one credential.
        """
        if self._version.rows is not None:
            FlowFileSave(self._graph, self._ceiling).write(self._version.rows)
        stored_by_key = {
            (model, str(node.uuid)): node
            for model in NODE_FIELDS_FREE_OF_THE_LOCK
            for node in model._default_manager.filter(graph=self._graph)
        }
        for node in stored_by_key.values():
            self._lock.expect(node)
        surface_nodes = [
            node for node in stored_by_key.values() if type(node) in _INLINE_SURFACE_ROWS
        ]
        self._surface_rows.read(surface_nodes)
        stored_tools = {
            (model, node_id): tool_ids
            for model in _INLINE_SURFACE_ROWS
            for node_id, tool_ids in _storage_tools_by_node(
                model, [node.pk for node in surface_nodes if type(node) is model]
            ).items()
        }
        viewable_file_ids = self._ceiling.viewable_files(
            {file_id for node in self._version.nodes.values() for file_id, _ in node.inline_rows}
            | {
                file_id
                for node in surface_nodes
                for file_id, _ in self._surface_rows.inline_items(node)
            }
        ).keys()
        for snapshot_id, version_node in self._version.nodes.items():
            stored = stored_by_key.get((version_node.model, version_node.uuid))
            if stored is not None:
                self._replaced[snapshot_id] = stored
            guarding = (
                nullcontext()
                if stored is None
                else self._lock.guarding_replacement(
                    _NODE_SERIALIZERS[type(stored)](context={}), stored
                )
            )
            with guarding:
                self._check_picks(snapshot_id, version_node, stored)
                if version_node.model in _INLINE_SURFACE_ROWS:
                    self._check_surfaces(
                        snapshot_id,
                        version_node,
                        stored,
                        stored_tools,
                        viewable_file_ids,
                    )

    def write_onto_restored_nodes(self, node_mapper: IDMapper) -> None:
        """Give the nodes the restore wrote the picks and own surface rows it checked.

        One query per pick field and per own-surface row model with rows to write.
        """
        row_ids: dict[tuple[type[Model], str], dict[int, frozenset[int]]] = {}
        own_rows: dict[tuple[type[Model], int], list[_VersionRow]] = {}
        for snapshot_id, version_node in self._version.nodes.items():
            new_id = node_mapper.get_or_none(NODE_MAPPING_KEY, snapshot_id)
            if new_id is None:
                continue
            for pick_field, picked_row_ids in self._row_ids_after.get(snapshot_id, {}).items():
                row_ids.setdefault((version_node.model, pick_field), {})[new_id] = picked_row_ids
            if snapshot_id in self._own_rows_after:
                own_rows[version_node.model, new_id] = self._own_rows_after[snapshot_id]
        for (model, pick_field), row_ids_by_node_id in row_ids.items():
            add_picks(model, pick_field, row_ids_by_node_id)
        write_own_surface_rows(own_rows)

    def assert_locked_nodes_unchanged(self, node_mapper: IDMapper) -> None:
        """Refuse the restore when it changed a node locked for the restorer.

        Call it once everything of the restored nodes is written.

        Raises:
            NodeLockedError: The restore changed a node locked for the restorer.
        """
        self._lock.assert_replacements_unchanged(
            {
                stored: new_id
                for snapshot_id, stored in self._replaced.items()
                if (new_id := node_mapper.get_or_none(NODE_MAPPING_KEY, snapshot_id)) is not None
            }
        )

    def _check_picks(
        self, snapshot_id: int, version_node: _VersionNode, stored: Model | None
    ) -> None:
        """Check each pick field the version gives the node, and keep the rows it picks once restored."""
        for slot in NODE_FILE_ACCESS_SLOTS.get(version_node.model, ()):
            file_ids = version_node.picks.get(slot.pick_field)
            if file_ids is None:
                picked_row_ids = frozenset(
                    ()
                    if stored is None
                    else (row.pk for row in getattr(stored, slot.pick_field).all())
                )
            else:
                # A pick of a file that is no row of the flow once restored, or one the
                # restorer cannot view, is not theirs to bring back.
                unpickable = set(self._pick_save.unpickable(file_ids))
                picked_row_ids = self._pick_save.check(
                    stored, slot, [file_id for file_id in file_ids if file_id not in unpickable]
                ).row_ids_after
            self._row_ids_after.setdefault(snapshot_id, {})[slot.pick_field] = picked_row_ids

    def _check_surfaces(
        self,
        snapshot_id: int,
        version_node: _VersionNode,
        stored: Model | None,
        stored_tools: Mapping[tuple[type[Model], int], set[int]],
        viewable_file_ids: Collection[int],
    ) -> None:
        """Check a task or agent node's surfaces as its save checks them, and keep its own surface's rows.

        Args:
            stored_tools: The storage tools each stored task or agent node's own surface
                allows, by (model, node id).
        """
        stored_items = [] if stored is None else self._surface_rows.inline_items(stored)
        own_rows = [
            *(item for item in version_node.inline_rows if item[0] in viewable_file_ids),
            *(item for item in stored_items if item[0] not in viewable_file_ids),
        ]
        self._own_rows_after[snapshot_id] = own_rows
        _assert_node_surfaces_may_change(
            self._ceiling,
            before=(
                NodeSurfaces()
                if stored is None
                else NodeSurfaces(
                    surface_ids=frozenset(self._surface_rows.surface_ids(stored)),
                    own_rows=tuple(row for _, row in stored_items),
                    storage_tools=frozenset(stored_tools.get((type(stored), stored.pk), ())),
                )
            ),
            after=NodeSurfaces(
                surface_ids=frozenset(version_node.surface_ids),
                own_rows=tuple(row for _, row in own_rows),
                storage_tools=frozenset(version_node.inline_tool_ids),
            ),
            rows_by_surface=_surface_rows,
            tools_by_surface=_storage_tools_by_surface,
            flow_access=lambda: self._flow_files.access,
        )
