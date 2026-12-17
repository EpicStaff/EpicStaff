"""The stored surface rows of task and agent nodes, the storage tools they allow, and their flow's rows, read together.

`_StoredNodeRows` serves the checks of one save; `StoredSurfaceRowsOfNodes` serves the node
lock and whoever shares its read.
"""

from collections.abc import Callable, Hashable, Iterable, Mapping
from functools import partial

from agents.models.surface_models import Surface
from django.db.models import Model, QuerySet
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.flow_files import FlowFilesOfRun
from tables.services.machine_file_access.rows import (
    _INLINE_SURFACE_ROWS,
    _ROW_COLUMNS,
    _storage_tools_by_node,
    _surface_rows,
)

# Where a save that checks several nodes keeps its `_StoredNodeRows`: the serializer context
# its node serializers share.
_STORED_NODE_ROWS_CONTEXT_KEY = "machine_file_access_stored_node_rows"

_SURFACE_FIELDS = ("surface_list", "inline_surface")


class _ReadOnce[Key: Hashable, Value]:
    """The values of many keys, read in one query on first use; each key's handed out once.

    A key asked again, or one that was not known when the values were read, is read
    on its own.
    """

    def __init__(
        self,
        keys: Callable[[], set[Key]],
        read: Callable[[set[Key]], dict[Key, Value]],
        missing: Callable[[], Value],
    ):
        self._keys = keys
        self._read = read
        self._missing = missing
        self._batch: tuple[set[Key], dict[Key, Value]] | None = None
        self._handed_out: set[Key] = set()

    def take(self, key: Key) -> Value:
        covered, values = self.batch()
        if key in covered and key not in self._handed_out:
            self._handed_out.add(key)
            return values.get(key, self._missing())
        return self._read({key}).get(key, self._missing())

    def batch(self) -> tuple[set[Key], dict[Key, Value]]:
        if self._batch is None:
            keys = set(self._keys())
            self._batch = (keys, self._read(keys) if keys else {})
        return self._batch


class _StoredNodeRows:
    """The stored surface rows of the task and agent nodes one save checks, one query per kind of row.

    A save checking several nodes (the flow bulk save) names each one first (`expect`);
    the first check then reads the stored rows of all of them: each task or agent node
    model's attached surfaces, own surface rows and own surface storage tools in one
    query each, and the rows of every surface those nodes list or are saved with in one
    more, and their flow's rows in one more. A save writes only the rows of the node it
    saves, never a surface's own rows, and its flow's rows before any node, so each
    node's check reads what it would have read alone. A node checked twice in one save
    reads its rows afresh the second time: its first save may have changed them.
    """

    def __init__(self):
        self._surface_nodes: dict[type[Model], set[int]] = {}
        self._incoming_surface_ids: set[int] = set()
        self._surface_ids = {
            model: _ReadOnce(
                partial(self._surface_nodes.get, model, set()),
                partial(_surface_ids_by_node, model),
                set,
            )
            for model in _INLINE_SURFACE_ROWS
        }
        self._inline_rows = {
            model: _ReadOnce(
                partial(self._surface_nodes.get, model, set()),
                partial(_inline_rows_by_node, model),
                list,
            )
            for model in _INLINE_SURFACE_ROWS
        }
        self._inline_tools = {
            model: _ReadOnce(
                partial(self._surface_nodes.get, model, set()),
                partial(_storage_tools_by_node, model),
                set,
            )
            for model in _INLINE_SURFACE_ROWS
        }
        self._by_surface: dict[Callable, tuple[set[int], dict]] = {}
        self._flow_files: dict[int, FlowFilesOfRun] = {}

    @classmethod
    def for_save(
        cls, context: Mapping, model: type[Model], node: Model | None, validated_data: dict
    ) -> "_StoredNodeRows":
        """Return the reader the save shares through `context`, else one for this node alone."""
        shared = context.get(_STORED_NODE_ROWS_CONTEXT_KEY)
        if shared is not None:
            return shared
        alone = cls()
        alone.expect(model, node, validated_data)
        return alone

    def expect(self, model: type[Model], node: Model | None, validated_data: Mapping) -> None:
        """Name a node the save checks, before any check reads; None for a node it creates."""
        if model not in _INLINE_SURFACE_ROWS:
            return
        # Its surfaces are checked only when the save carries them.
        if not any(field in validated_data for field in _SURFACE_FIELDS):
            return
        if node is not None:
            self._surface_nodes.setdefault(model, set()).add(node.pk)
        self._incoming_surface_ids |= {
            surface.pk for surface in validated_data.get("surface_list", ())
        }

    def surface_ids(self, model: type[Model], node: Model) -> set[int]:
        """Return the live surfaces a task or agent node lists."""
        return self._surface_ids[model].take(node.pk)

    def inline_rows(self, model: type[Model], node: Model) -> list[FileAccessRow]:
        """Return the stored rows of a task or agent node's own surface."""
        return self._inline_rows[model].take(node.pk)

    def inline_storage_tools(self, model: type[Model], node: Model) -> set[int]:
        """Return the tools using storage a task or agent node's own surface allows."""
        return self._inline_tools[model].take(node.pk)

    def rows_by_surface(self, surface_ids: Iterable[int]) -> dict[int, list[FileAccessRow]]:
        """Return the rows of each of the surfaces, by surface id, as `_surface_rows` does."""
        return self._of_surfaces(_surface_rows, surface_ids)

    def flow_rows(self, graph_id: int) -> list[FileAccessRow]:
        """Return the rows of the flow's Flow files, as its run reads them (`FlowFilesOfRun.rows`).

        Read on first use, once per flow: call it only once the save has stored the Flow
        files it carries.
        """
        return self.flow_files(graph_id).rows

    def flow_files(self, graph_id: int) -> FlowFilesOfRun:
        """Return the flow's Flow files as this save reads them, its rows and picks each read on first use."""
        if graph_id not in self._flow_files:
            self._flow_files[graph_id] = FlowFilesOfRun(graph_id)
        return self._flow_files[graph_id]

    def _of_surfaces[Value](
        self, read: Callable[[set[int]], dict[int, Value]], surface_ids: Iterable[int]
    ) -> dict[int, Value]:
        """What `read` gives each surface: read once for every surface the save names, then per miss."""
        if read not in self._by_surface:
            covered = self._incoming_surface_ids.union(
                *(
                    ids
                    for reader in self._surface_ids.values()
                    for ids in reader.batch()[1].values()
                )
            )
            self._by_surface[read] = (covered, read(covered))
        covered, values = self._by_surface[read]
        wanted = set(surface_ids)
        found = {surface_id: values[surface_id] for surface_id in wanted & values.keys()}
        return found | read(wanted - covered)


_NodeKey = tuple[type[Model], int]


class StoredSurfaceRowsOfNodes:
    """The stored surface rows of task and agent nodes, read for many nodes at once and kept.

    `read` reads every node it is given and has not read yet: each node model's listed
    surfaces and own surface rows in one query each, and the rows of every surface not
    read yet in one more. What is read is kept, so readers sharing one instance (the node
    lock and a flow's file access summary) read each node once. Unlike `_StoredNodeRows`,
    which a save asks once per node check, nothing is read afresh.
    """

    def __init__(self):
        self._surface_ids: dict[_NodeKey, set[int]] = {}
        self._inline_items: dict[_NodeKey, list[tuple[int, FileAccessRow]]] = {}
        self._rows_by_surface: dict[int, list[FileAccessRow]] = {}

    def read(self, nodes: Iterable[Model]) -> None:
        """Read the surface rows of the task and agent nodes among `nodes` not read yet."""
        unread: dict[type[Model], set[int]] = {}
        for node in nodes:
            model = type(node)
            if model in _INLINE_SURFACE_ROWS and (model, node.pk) not in self._surface_ids:
                unread.setdefault(model, set()).add(node.pk)
        for model, node_ids in unread.items():
            surface_ids_by_node = _surface_ids_by_node(model, node_ids)
            inline_items_by_node = _inline_items_by_node(model, node_ids)
            for node_id in node_ids:
                self._surface_ids[model, node_id] = surface_ids_by_node.get(node_id, set())
                self._inline_items[model, node_id] = inline_items_by_node.get(node_id, [])
        unread_surface_ids = set().union(*self._surface_ids.values()) - self._rows_by_surface.keys()
        if unread_surface_ids:
            rows_by_surface = _surface_rows(unread_surface_ids)
            for surface_id in unread_surface_ids:
                self._rows_by_surface[surface_id] = rows_by_surface.get(surface_id, [])

    def surface_ids(self, node: Model) -> set[int]:
        """The live surfaces a read node lists."""
        return self._surface_ids[type(node), node.pk]

    def rows_of_surface(self, surface_id: int) -> list[FileAccessRow]:
        """The rows of a surface a read node lists."""
        return self._rows_by_surface[surface_id]

    def inline_rows(self, node: Model) -> list[FileAccessRow]:
        """The rows of a read node's own surface."""
        return [row for _, row in self.inline_items(node)]

    def inline_items(self, node: Model) -> list[tuple[int, FileAccessRow]]:
        """The rows of a read node's own surface, each with its storage file's id."""
        return self._inline_items[type(node), node.pk]

    def row_sets(self, node: Model) -> list[list[FileAccessRow]]:
        """The rows of each surface a read node combines: each listed surface's, then its own."""
        return [
            *(self.rows_of_surface(surface_id) for surface_id in self.surface_ids(node)),
            self.inline_rows(node),
        ]

    def shown_row_sets(
        self, nodes: Iterable[Model], shown_surfaces: QuerySet | None
    ) -> dict[_NodeKey, list[list[FileAccessRow]]]:
        """The rows of each surface of these read nodes that a person is shown, by node.

        A node's own surface is shown whenever any surface content is; a listed one when it
        is among `shown_surfaces` (`surfaces_shown_to`). One query for all the nodes; none
        when they list no surface. No entry at all when no surface content is shown.
        """
        if shown_surfaces is None:
            return {}
        nodes = list(nodes)
        listed_surface_ids = set().union(*(self.surface_ids(node) for node in nodes))
        shown_surface_ids = (
            set(shown_surfaces.filter(pk__in=listed_surface_ids).values_list("pk", flat=True))
            if listed_surface_ids
            else set()
        )
        return {
            (type(node), node.pk): [
                *(
                    self.rows_of_surface(surface_id)
                    for surface_id in self.surface_ids(node)
                    if surface_id in shown_surface_ids
                ),
                self.inline_rows(node),
            ]
            for node in nodes
        }


def _surface_ids_by_node(model: type[Model], node_ids: set[int]) -> dict[int, set[int]]:
    # Through the surfaces' default manager, as `node.surface_list` reads them: binned
    # surfaces are left out.
    node_field = model._meta.get_field("surface_list").related_query_name()
    surface_ids: dict[int, set[int]] = {}
    for node_id, surface_id in Surface._default_manager.filter(
        **{f"{node_field}__in": node_ids}
    ).values_list(node_field, "pk"):
        surface_ids.setdefault(node_id, set()).add(surface_id)
    return surface_ids


def _inline_rows_by_node(model: type[Model], node_ids: set[int]) -> dict[int, list[FileAccessRow]]:
    return {
        node_id: [row for _, row in items]
        for node_id, items in _inline_items_by_node(model, node_ids).items()
    }


def _inline_items_by_node(
    model: type[Model], node_ids: set[int]
) -> dict[int, list[tuple[int, FileAccessRow]]]:
    """The own-surface rows of these task or agent nodes, each with its file's id, by node id; one query."""
    item_model, node_path = _INLINE_SURFACE_ROWS[model]
    items: dict[int, list[tuple[int, FileAccessRow]]] = {}
    for node_id, file_id, *row in item_model.objects.filter(
        **{f"{node_path}__in": node_ids}
    ).values_list(node_path, "storage_file_id", *_ROW_COLUMNS):
        items.setdefault(node_id, []).append((file_id, tuple(row)))
    return items
