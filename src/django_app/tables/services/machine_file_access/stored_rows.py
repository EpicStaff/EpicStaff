"""The stored file access rows of the nodes one save checks, and the storage tools they allow, read together."""

from collections.abc import Callable, Hashable, Iterable, Mapping
from functools import partial

from agents.models.surface_models import Surface
from django.db.models import Model
from tables.models.node_storage_access_models import NodeStorageAccessItem
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.node_lists import _MACHINE_SLOTS
from tables.services.machine_file_access.rows import (
    _INLINE_SURFACE_ROWS,
    _ROW_COLUMNS,
    _storage_tools_by_node,
    _storage_tools_by_surface,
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
    """The stored file access rows of the nodes one save checks, one query per kind of row.

    A save checking several nodes (the flow bulk save) names each one first (`expect`);
    the first check then reads the stored rows of all of them: every node list in one
    query, each task or agent node model's attached surfaces, own surface rows and own
    surface storage tools in one query each, and the rows and the storage tools of every
    surface those nodes list or are saved with in one more each. A save writes only the
    rows of the node it saves, and never a surface's own rows or tools, so each node's
    check reads what it would have read alone. A node checked
    twice in one save reads its rows afresh the second time: its first save may have
    changed them.
    """

    def __init__(self):
        self._nodes: dict[type[Model], dict[int, Model]] = {}
        self._surface_nodes: dict[type[Model], set[int]] = {}
        self._incoming_surface_ids: set[int] = set()
        self._list_rows = _ReadOnce(self._expected_list_ids, _rows_by_list, list)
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
        if node is not None and model in _MACHINE_SLOTS:
            self._nodes.setdefault(model, {})[node.pk] = node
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

    def node_list_rows(self, node: Model, list_field: str) -> list[FileAccessRow]:
        """Return the stored rows of one of the node's lists; none for a node without it."""
        list_id = getattr(node, f"{list_field}_id")
        return [] if list_id is None else self._list_rows.take(list_id)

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

    def storage_tools_by_surface(self, surface_ids: Iterable[int]) -> dict[int, set[int]]:
        """Return the tools using storage each of the surfaces allows, as `_storage_tools_by_surface` does."""
        return self._of_surfaces(_storage_tools_by_surface, surface_ids)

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

    def _expected_list_ids(self) -> set[int]:
        return {
            getattr(node, f"{slot.list_field}_id")
            for model, nodes in self._nodes.items()
            for slot in _MACHINE_SLOTS[model]
            for node in nodes.values()
        } - {None}


def _rows_by_list(list_ids: set[int]) -> dict[int, list[FileAccessRow]]:
    rows: dict[int, list[FileAccessRow]] = {}
    items = NodeStorageAccessItem.objects.filter(access_list_id__in=list_ids)
    for list_id, *row in items.values_list("access_list_id", *_ROW_COLUMNS):
        rows.setdefault(list_id, []).append(tuple(row))
    return rows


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
    item_model, node_path = _INLINE_SURFACE_ROWS[model]
    rows: dict[int, list[FileAccessRow]] = {}
    items = item_model.objects.filter(**{f"{node_path}__in": node_ids})
    for node_id, *row in items.values_list(node_path, *_ROW_COLUMNS):
        rows.setdefault(node_id, []).append(tuple(row))
    return rows
