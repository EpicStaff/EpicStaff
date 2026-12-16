"""The node lock: a node is read-only for a person who does not hold all the file access it has.

A code, File Extractor or Audio node has the rows of its flow's Flow files it picked, as its
machine gets them (View alone for one that only reads); an agent or task node has what it
gets in its flow (`effective_rows`: its surfaces capped by the Flow files). A person who
lacks an action of those, judged as the delegation ceiling judges giving it, may change
nothing of the node but the fields of `NODE_FIELDS_FREE_OF_THE_LOCK` (its position and its
connections); they may still delete it. Edges are rows of their own, never part of a node.

The lock is an allow-list: a save of a locked node is compared, as the node renders before
and after it, children included, without the free fields. A field added to a node later
is locked without anyone listing it, and a field sent as it is stored is no change.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass

from django.db.models import Model
from rbac.authorship.last_edit import (
    comparable_state,
    reload_persisted_state,
    state_serializer_for,
)
from rest_framework import serializers
from tables.models.graph_models import ClassificationDecisionTableNode
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.errors import (
    FlowFilePickDeniedError,
    NodeSurfacesDeniedError,
)
from tables.services.machine_file_access.flow_cap import effective_rows
from tables.services.machine_file_access.flow_files import NODE_FILE_ACCESS_SLOTS, FlowFilesOfRun
from tables.services.machine_file_access.rows import _INLINE_SURFACE_ROWS, _surface_rows
from tables.services.machine_file_access.stored_rows import (
    _inline_rows_by_node,
    _surface_ids_by_node,
)

# Where a save of several nodes (the flow bulk save), or of a node with children written
# outside its serializer (the classification table service), keeps its `NodeFileAccessLock`:
# the serializer context its node serializers share.
NODE_FILE_ACCESS_LOCK_CONTEXT_KEY = "node_file_access_lock"

_EVERY_NODE_FREE_FIELDS = frozenset({"metadata"})

# What a save may change on a node locked for the saver, by node model: its canvas
# `metadata` (the position), and the routing fields that connect a decision table to other
# nodes. `<list field>.<field>` is a field of each item of a list. Every node model with
# file access is a key; whatever a model's entry does not name is locked.
NODE_FIELDS_FREE_OF_THE_LOCK: dict[type[Model], frozenset[str]] = {
    **dict.fromkeys((*NODE_FILE_ACCESS_SLOTS, *_INLINE_SURFACE_ROWS), _EVERY_NODE_FREE_FIELDS),
    ClassificationDecisionTableNode: _EVERY_NODE_FREE_FIELDS
    | {"default_next_node_id", "next_error_node_id", "condition_groups.next_node_id"},
}

# The refusals of a grant a save of a node may meet before it is written. Each needs a
# change of the node's picks or surfaces, so on a locked node the lock answers instead.
_GRANT_REFUSALS = (FlowFilePickDeniedError, NodeSurfacesDeniedError)

_NodeKey = tuple[type[Model], int]


@dataclass
class _GuardedSave:
    """A save of a locked node: the node, and how it rendered before the save wrote anything."""

    node: Model
    state_serializer: serializers.BaseSerializer
    state_before: dict


class NodeFileAccessLock:
    """Whether nodes of one flow are locked for one person, and the guard of their saves.

    The file access of the nodes is read, and the person's actions on it judged, once for
    every node named by `expect` and not judged yet, at the first node judged: one query for
    the flow's rows, one per pick field, three for the surfaces of agent and task nodes,
    and the ceiling's queries.

    Args:
        ceiling: The person's delegation ceiling.
        flow_files: The flow's Flow files, read when first used: in a save, once the save
            has stored the Flow files it carries and before it writes any node.
    """

    def __init__(self, ceiling: MachineFileAccessCeiling, flow_files: FlowFilesOfRun):
        self._ceiling = ceiling
        self._flow_files = flow_files
        self._expected: dict[_NodeKey, Model] = {}
        self._rows_by_node: dict[_NodeKey, list[FileAccessRow]] = {}
        self._locked: set[_NodeKey] = set()
        self._guarded: list[_GuardedSave] = []

    def expect(self, node: Model) -> None:
        """Name a stored node to judge together with the first node judged."""
        if type(node) in NODE_FIELDS_FREE_OF_THE_LOCK:
            self._expected.setdefault(_key(node), node)

    def is_locked(self, node: Model) -> bool:
        """Return whether the person lacks an action of the file access the node has as stored.

        A node without file access, or of a model that has none, is never locked.
        """
        if type(node) not in NODE_FIELDS_FREE_OF_THE_LOCK:
            return False
        key = _key(node)
        if key not in self._rows_by_node:
            unjudged = {
                expected_key: expected
                for expected_key, expected in self._expected.items()
                if expected_key not in self._rows_by_node
            }
            self._judge({**unjudged, key: node})
        return key in self._locked

    @contextmanager
    def guarding(self, serializer: serializers.BaseSerializer, node: Model) -> Iterator[None]:
        """Guard the save of a stored node by `serializer`, which writes it inside this block.

        Enter it under the flow's save lock, before the save checks or writes anything of
        the node. A node not locked for the person is not guarded. A locked one is
        rendered now, and `assert_locked_nodes_unchanged` compares it once every write of
        the save is done. A grant the save is refused inside the block (a new pick, a
        surface) changes a locked node, so it is refused as the lock refuses it.

        Raises:
            NodeLockedError: The node is locked and the save is refused a grant on it.
        """
        if not self.is_locked(node):
            yield
            return
        state_serializer = state_serializer_for(serializer)
        # Read afresh: the save may have dropped picks of rows it removed from the Flow
        # files since the node was loaded, and dropping those is no change of the node.
        reload_persisted_state(node)
        self._guarded.append(
            _GuardedSave(node, state_serializer, self._state(state_serializer, node))
        )
        try:
            yield
        except _GRANT_REFUSALS:
            self._refuse([node])
            raise

    def assert_locked_nodes_unchanged(self) -> None:
        """Refuse the save when it changed a guarded node beyond the fields free of the lock.

        Call it once the save has written everything of its nodes, their children and
        routing included, inside the save's transaction.

        Raises:
            NodeLockedError: The save changed a node locked for the person; told for every
                such node at once.
        """
        changed = []
        for guarded in self._guarded:
            reload_persisted_state(guarded.node)
            if self._state(guarded.state_serializer, guarded.node) != guarded.state_before:
                changed.append(guarded.node)
        self._guarded.clear()
        if changed:
            self._refuse(changed)

    def _judge(self, nodes: Mapping[_NodeKey, Model]) -> None:
        rows_by_node = self._access_rows(nodes.values())
        self._rows_by_node.update(rows_by_node)
        self._locked |= self._ceiling.keys_refused(rows_by_node)

    def _refuse(self, nodes: Iterable[Model]) -> None:
        """Raise the lock's refusal of changing these locked nodes."""
        self._ceiling.assert_may_change_node(
            [row for node in nodes for row in self._rows_by_node[_key(node)]]
        )

    def _access_rows(self, nodes: Iterable[Model]) -> dict[_NodeKey, list[FileAccessRow]]:
        """The file access each of these stored nodes has, as rows the ceiling judges, by node."""
        rows_by_node: dict[_NodeKey, list[FileAccessRow]] = {}
        surface_node_ids: dict[type[Model], set[int]] = defaultdict(set)
        for node in nodes:
            model = type(node)
            rows_by_node[_key(node)] = [
                row
                for slot in NODE_FILE_ACCESS_SLOTS.get(model, ())
                for row in self._flow_files.rows_of(node, slot)
            ]
            if model in _INLINE_SURFACE_ROWS:
                surface_node_ids[model].add(node.pk)
        if not surface_node_ids:
            return rows_by_node
        surface_ids_by_node = {
            model: _surface_ids_by_node(model, node_ids)
            for model, node_ids in surface_node_ids.items()
        }
        inline_rows_by_node = {
            model: _inline_rows_by_node(model, node_ids)
            for model, node_ids in surface_node_ids.items()
        }
        rows_by_surface = _surface_rows(
            surface_id
            for surface_ids_of_model in surface_ids_by_node.values()
            for surface_ids in surface_ids_of_model.values()
            for surface_id in surface_ids
        )
        for model, node_ids in surface_node_ids.items():
            for node_id in node_ids:
                surface_ids = surface_ids_by_node[model].get(node_id, set())
                rows_by_node[model, node_id] = effective_rows(
                    [
                        *(rows_by_surface.get(surface_id, ()) for surface_id in surface_ids),
                        inline_rows_by_node[model].get(node_id, []),
                    ],
                    self._flow_files.rows,
                )
        return rows_by_node

    @staticmethod
    def _state(state_serializer: serializers.BaseSerializer, node: Model) -> dict:
        """The node as a save compares it: its comparable state without the fields free of the lock."""
        return comparable_state(
            state_serializer, node, without=NODE_FIELDS_FREE_OF_THE_LOCK[type(node)]
        )


def _key(node: Model) -> _NodeKey:
    return type(node), node.pk
