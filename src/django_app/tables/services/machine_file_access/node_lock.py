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

from collections.abc import Hashable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial

from django.db.models import Model, QuerySet
from rbac.authorship.last_edit import (
    comparable_state,
    reload_persisted_state,
    state_serializer_for,
)
from rest_framework import serializers
from tables.models.graph_models import ClassificationDecisionTableNode
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling, reached_in
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.errors import (
    FlowFilePickDeniedError,
    NodeSurfacesDeniedError,
)
from tables.services.machine_file_access.flow_cap import effective_rows
from tables.services.machine_file_access.flow_files import NODE_FILE_ACCESS_SLOTS, FlowFilesOfRun
from tables.services.machine_file_access.rows import _INLINE_SURFACE_ROWS, shown_row_sets
from tables.services.machine_file_access.stored_rows import StoredSurfaceRowsOfNodes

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

# Fields a node renders that hold the database id of another of its child rows, next to a
# field naming that same row (a condition group's `prompt` and its `prompt_key`, unique in
# the node), by node model. The id changes whenever that row is written anew (a version
# restore writes every node anew), so the lock compares the reference by its name: a
# change of the reference changes the name.
_REFERENCES_COMPARED_BY_NAME: dict[type[Model], frozenset[str]] = {
    ClassificationDecisionTableNode: frozenset({"condition_groups.prompt"}),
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
        surface_rows: The stored surface rows of the flow's task and agent nodes, when
            another reader shares them; else the lock reads its own.
    """

    def __init__(
        self,
        ceiling: MachineFileAccessCeiling,
        flow_files: FlowFilesOfRun,
        surface_rows: StoredSurfaceRowsOfNodes | None = None,
    ):
        self._ceiling = ceiling
        self._flow_files = flow_files
        self._surface_rows = surface_rows or StoredSurfaceRowsOfNodes()
        self._expected: dict[_NodeKey, Model] = {}
        self._rows_by_node: dict[_NodeKey, list[FileAccessRow]] = {}
        self._locked: set[_NodeKey] = set()
        self._guarded: list[_GuardedSave] = []
        self._replaced: list[_GuardedSave] = []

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
        guarded = self._guard(serializer, node)
        if guarded is not None:
            self._guarded.append(guarded)
        with self._refusing_grants_as_locked(node):
            yield

    @contextmanager
    def guarding_replacement(
        self, serializer: serializers.BaseSerializer, node: Model
    ) -> Iterator[None]:
        """Guard a stored node a save deletes to write another in its place (a version restore).

        As `guarding`, but the node the save writes in its place is compared
        (`assert_replacements_unchanged`), its own id aside. Enter it before the save
        deletes the node.

        Raises:
            NodeLockedError: The node is locked and the save is refused a grant on it.
        """
        guarded = self._guard(serializer, node)
        if guarded is not None:
            self._replaced.append(guarded)
        with self._refusing_grants_as_locked(node):
            yield

    def assert_replacements_unchanged(self, replacement_ids: Mapping[Model, int]) -> None:
        """Refuse the save when the node it wrote in place of a guarded one differs beyond the free fields.

        Call it once the save has written everything of the new nodes, inside its
        transaction. One query per guarded node replaced.

        Args:
            replacement_ids: The id of the node written in place of each stored node;
                a guarded node without one was deleted, which the lock allows.

        Raises:
            NodeLockedError: A replacement of a node locked for the person differs from
                it; told for every such node at once.
        """
        changed = []
        for guarded in self._replaced:
            replacement_id = replacement_ids.get(guarded.node)
            if replacement_id is None:
                continue
            replacement = type(guarded.node)._default_manager.get(pk=replacement_id)
            if self._state(guarded.state_serializer, replacement) != guarded.state_before:
                changed.append(guarded.node)
        self._replaced.clear()
        if changed:
            self._refuse(changed)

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

    def _guard(self, serializer: serializers.BaseSerializer, node: Model) -> _GuardedSave | None:
        """The node as it renders before the save, when it is locked; None when it is not."""
        if not self.is_locked(node):
            return None
        state_serializer = state_serializer_for(serializer)
        # Read afresh: the save may have dropped picks of rows it removed from the Flow
        # files since the node was loaded, and dropping those is no change of the node.
        reload_persisted_state(node)
        return _GuardedSave(node, state_serializer, self._state(state_serializer, node))

    @contextmanager
    def _refusing_grants_as_locked(self, node: Model) -> Iterator[None]:
        """Turn a grant refused on a locked node into the lock's refusal of changing it."""
        try:
            yield
        except _GRANT_REFUSALS:
            if self.is_locked(node):
                self._refuse([node])
            raise

    def _judge(self, nodes: Mapping[_NodeKey, Model]) -> None:
        rows_by_node = self._access_rows(nodes.values())
        self._rows_by_node.update(rows_by_node)
        self._locked |= self._ceiling.keys_refused(rows_by_node)

    def _refuse(self, nodes: Iterable[Model]) -> None:
        """Raise the lock's refusal of changing these locked nodes.

        Judged on all the access the nodes have; told only of what the person may be told
        they have (`_told_rows`, read only for the refusal).
        """
        nodes = list(nodes)
        self._ceiling.assert_may_change_node(
            [row for node in nodes for row in self._rows_by_node[_key(node)]],
            told_rows=partial(self._told_rows, nodes),
        )

    def _told_rows(self, nodes: list[Model]) -> list[FileAccessRow]:
        """The access of these judged nodes the person may be told of.

        A picked row is theirs to see. Of an agent or task node, only what the surfaces
        they are shown give it in its flow (as `FlowFileAccessSummary` shows them) and it
        really has: what only a surface they are not shown gives is never told. One query
        for all the nodes.
        """
        surface_nodes = [node for node in nodes if type(node) in _INLINE_SURFACE_ROWS]
        shown_by_node = (
            self._surface_rows.shown_row_sets(surface_nodes, self._ceiling.shown_surfaces())
            if surface_nodes
            else {}
        )
        told_rows = []
        for node in nodes:
            key = _key(node)
            if type(node) in _INLINE_SURFACE_ROWS:
                told_rows += told_rows_of_surface_node(
                    shown_by_node.get(key, []), self._flow_files.rows, self._rows_by_node[key]
                )
            else:
                told_rows += self._rows_by_node[key]
        return told_rows

    def _access_rows(self, nodes: Iterable[Model]) -> dict[_NodeKey, list[FileAccessRow]]:
        """The file access each of these stored nodes has, as rows the ceiling judges, by node."""
        nodes = list(nodes)
        self._surface_rows.read(nodes)
        rows_by_node: dict[_NodeKey, list[FileAccessRow]] = {}
        for node in nodes:
            model = type(node)
            rows_by_node[_key(node)] = [
                row
                for slot in NODE_FILE_ACCESS_SLOTS.get(model, ())
                for row in self._flow_files.rows_of(node, slot)
            ]
            if model in _INLINE_SURFACE_ROWS:
                rows_by_node[_key(node)] = effective_rows(
                    self._surface_rows.row_sets(node), self._flow_files.rows
                )
        return rows_by_node

    @staticmethod
    def _state(state_serializer: serializers.BaseSerializer, node: Model) -> dict:
        """The node as a save compares it: its comparable state without the fields free of the lock.

        What a node written in place of another (a version restore) gets anew while it
        stays the same node is left out too: its own id, which names the row and is no
        content of it, and the references compared by name (`_REFERENCES_COMPARED_BY_NAME`).
        Its child rows' database ids are left out by `comparable_state` already; ids a
        client gives (a decision table's sections) are kept, and the restore keeps them.
        """
        model = type(node)
        return comparable_state(
            state_serializer,
            node,
            without={
                *NODE_FIELDS_FREE_OF_THE_LOCK[model],
                *_REFERENCES_COMPARED_BY_NAME.get(model, ()),
                "id",
            },
        )


def told_rows_of_surface_node(
    shown_surface_rows: Iterable[Iterable[FileAccessRow]],
    flow_rows: Iterable[FileAccessRow] | None,
    rows: Sequence[FileAccessRow],
) -> list[FileAccessRow]:
    """The access of a machine with surfaces a refusal may tell a person of.

    Only what the surfaces they are shown give the machine, as it is judged: what only a
    surface they are not shown gives is never told.

    Args:
        shown_surface_rows: The rows of each surface of the machine the person is shown
            (`shown_row_sets`).
        flow_rows: The rows of the flow of an agent or task node, which cap its
            surfaces: what it gets there and really has is told (`reached_in`). None for
            a machine judged on its surfaces' rows as they are (a python tool's
            machines): those rows are told.
        rows: All the access the machine has, as judged.
    """
    if flow_rows is None:
        return [row for surface_rows in shown_surface_rows for row in surface_rows]
    return reached_in(effective_rows(shown_surface_rows, flow_rows), rows)


def told_rows_of_surface_machines[Key: Hashable](
    shown_surfaces: QuerySet | None,
    machines: Mapping[Key, tuple[Iterable[int], Sequence[FileAccessRow]]],
    rows_by_surface: Mapping[int, Sequence[FileAccessRow]],
    rows_by_machine: Mapping[Key, Sequence[FileAccessRow]],
    flow_rows_by_machine: Mapping[Key, Sequence[FileAccessRow]] | None = None,
) -> list[FileAccessRow]:
    """What a refusal may tell a person of the access of these machines with surfaces (`told_rows_of_surface_node`).

    One query for all the machines; none when they list no surface.

    Args:
        shown_surfaces: The surfaces the person is shown (`MachineFileAccessCeiling.shown_surfaces`).
        machines: Each machine's listed surface ids and own surface rows.
        rows_by_surface: The rows of each listed surface.
        rows_by_machine: All the access each machine has, as judged.
        flow_rows_by_machine: The rows of each agent or task node's flow; None for
            machines judged uncapped.
    """
    shown = shown_row_sets(
        shown_surfaces, machines, lambda surface_id: rows_by_surface.get(surface_id, [])
    )
    return [
        row
        for key in machines
        for row in told_rows_of_surface_node(
            shown.get(key, []),
            None if flow_rows_by_machine is None else flow_rows_by_machine[key],
            rows_by_machine[key],
        )
    ]


def _key(node: Model) -> _NodeKey:
    return type(node), node.pk
