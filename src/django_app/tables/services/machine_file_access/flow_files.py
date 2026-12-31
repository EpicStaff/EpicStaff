"""Flow files: the rows of a flow's `GraphStorageFilePermission` and the node fields picking them.

A row holds a bitmask of four actions (List, View, Edit, Delete as the `Permission` bits
`LIST`, `READ`, `UPDATE`, `DELETE`); the wire carries them as the role action codes.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property

from agents.models.surface_models import StorageAccess
from django.db.models import F, Field, Model, QuerySet
from rbac.access.bitmask import actions_to_bitmask, bitmask_to_actions
from tables.models import GraphStorageFilePermission
from tables.models.graph_models import (
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    FileExtractorNode,
    PythonNode,
    WebhookTriggerNode,
)
from tables.services.machine_file_access.file_access_entries import FileAccessRow, entry_path
from tables.services.machine_file_access.file_access_resolution import (
    ResolvedAccess,
    narrow_to_picks,
    resolve_list,
)

# The action codes of a row, in the order of the flags of a `FileAccessRow`
# (can_list, can_view, can_edit, can_delete).
FLOW_FILE_ACTIONS: tuple[str, ...] = ("list", "read", "update", "delete")

_FLAG_BITS: tuple[int, ...] = tuple(actions_to_bitmask([action]) for action in FLOW_FILE_ACTIONS)

# The columns `flow_file_access_row` takes, for a query over `GraphStorageFilePermission`.
FLOW_FILE_ROW_COLUMNS: tuple[str, ...] = (
    "storage_file__path",
    "storage_file__item_type",
    "permissions",
)


def flow_file_actions(permissions: int) -> list[str]:
    """The action codes a row's bitmask holds, in `FLOW_FILE_ACTIONS` order."""
    return bitmask_to_actions(permissions, list(FLOW_FILE_ACTIONS))


def flow_file_permissions(actions: list[str]) -> int:
    """The bitmask of these action codes.

    Raises:
        ValueError: An action a flow file cannot hold (`create`, `export`, an unknown code).
    """
    unknown = [action for action in actions if action not in FLOW_FILE_ACTIONS]
    if unknown:
        raise ValueError(f"Not a flow file action: {unknown!r}")
    return actions_to_bitmask(actions)


def flow_file_access_row(path: str, item_type: str, permissions: int) -> FileAccessRow:
    """A flow file row as the resolver and the ceiling read it: a set bit allows, a clear one is unset."""
    return (
        path,
        item_type,
        *(StorageAccess.ALLOW if permissions & bit else StorageAccess.UNSET for bit in _FLAG_BITS),
    )


def flow_file_row_permissions(row: FileAccessRow) -> int:
    """The bitmask of a row as `flow_file_access_row` builds it: the bit of each allowed flag."""
    _, _, *values = row
    return sum(
        bit for bit, value in zip(_FLAG_BITS, values, strict=True) if value == StorageAccess.ALLOW
    )


@dataclass(frozen=True)
class NodeFileAccessSlot:
    """One machine of a node: the field picking its flow's rows and the code it runs.

    Attributes:
        pick_field: The node's many-to-many field to `GraphStorageFilePermission`.
        code_fields: Nested PythonCode fields of the node that hold the code.
        view_only: The machine only ever reads: of what its picks give, it keeps View alone.
    """

    pick_field: str
    code_fields: tuple[str, ...]
    view_only: bool

    def picked_access(
        self, flow: ResolvedAccess, picked: Iterable[tuple[str, str]]
    ) -> ResolvedAccess:
        """Return what this machine gets from its flow's resolved Flow files through the rows it picks.

        The flow's result at and under each picked row, View alone when it only reads
        (`narrow_to_picks`): a picked folder also gives what the rows inside it allow,
        and a pick never opens what the flow closes.

        Args:
            flow: Every row of the flow, resolved (`FlowFilesOfRun.access`).
            picked: The (path, item type) of each row it picks.
        """
        return narrow_to_picks(
            flow,
            [entry_path(path, item_type) for path, item_type in picked],
            view_only=self.view_only,
        )


# Every node model that picks flow files. Adding one: give the model its pick field
# (`_graph_storage_file_permissions_field`) and add its slots here.
NODE_FILE_ACCESS_SLOTS: dict[type[Model], tuple[NodeFileAccessSlot, ...]] = {
    PythonNode: (
        NodeFileAccessSlot("graph_storage_file_permissions", ("python_code",), view_only=False),
    ),
    WebhookTriggerNode: (
        NodeFileAccessSlot("graph_storage_file_permissions", ("python_code",), view_only=False),
    ),
    ClassificationDecisionTableNode: (
        NodeFileAccessSlot(
            "pre_graph_storage_file_permissions", ("pre_python_code",), view_only=False
        ),
        NodeFileAccessSlot(
            "post_graph_storage_file_permissions", ("post_python_code",), view_only=False
        ),
    ),
    FileExtractorNode: (NodeFileAccessSlot("graph_storage_file_permissions", (), view_only=True),),
    AudioTranscriptionNode: (
        NodeFileAccessSlot("graph_storage_file_permissions", (), view_only=True),
    ),
}


def slot_running(model: type[Model], code_field: str) -> NodeFileAccessSlot:
    """The slot of `model` whose machine runs the code of its `code_field`."""
    (slot,) = (slot for slot in NODE_FILE_ACCESS_SLOTS[model] if code_field in slot.code_fields)
    return slot


def _pick_links(model: type[Model], pick_field: str) -> tuple[type[Model], Field, Field]:
    """The link table of a pick field, and its fields naming the node and the picked row."""
    field = model._meta.get_field(pick_field)
    links = field.remote_field.through
    return (
        links,
        links._meta.get_field(field.m2m_field_name()),
        links._meta.get_field(field.m2m_reverse_field_name()),
    )


def add_picks(
    model: type[Model], pick_field: str, row_ids_by_node_id: Mapping[int, Iterable[int]]
) -> None:
    """Store picks of nodes of `model` through `pick_field`, rows by node id, in one query.

    For nodes a copy or a version restore has just created: none of the picks is stored yet.
    """
    links, node_link, row_link = _pick_links(model, pick_field)
    links.objects.bulk_create(
        links(**{node_link.attname: node_id, row_link.attname: row_id})
        for node_id, row_ids in row_ids_by_node_id.items()
        for row_id in row_ids
    )


def live_flow_file_rows(graph_id: int) -> QuerySet[GraphStorageFilePermission]:
    """Return the rows of a flow's Flow files that give it anything: rows of its organization's live files.

    A row naming another organization's file, or a file in the recycle bin, gives nothing,
    so a live file at a binned file's path is decided by live rows alone. A run and a save
    of the Flow files read these rows.
    """
    return GraphStorageFilePermission.objects.filter(
        graph_id=graph_id, storage_file__org_id=F("graph__org_id"), storage_file__active=True
    )


def flow_rows_with_binned(graph_ids: Iterable[int]) -> dict[int, list[FileAccessRow]]:
    """Return the rows of each of these flows' Flow files, by flow id, rows in the recycle bin included.

    As `FlowFilesOfRun.rows` reads one flow's, for flows a restore may bring back: binning
    a flow bins its rows with it. One query; no ids, no query.
    """
    graph_ids = set(graph_ids)
    if not graph_ids:
        return {}
    rows: dict[int, list[FileAccessRow]] = {}
    for graph_id, *columns in GraphStorageFilePermission.all_objects.filter(
        graph_id__in=graph_ids, storage_file__org_id=F("graph__org_id")
    ).values_list("graph_id", *FLOW_FILE_ROW_COLUMNS):
        rows.setdefault(graph_id, []).append(flow_file_access_row(*columns))
    return rows


def picks_with_binned(
    model: type[Model], node_ids: Iterable[int]
) -> dict[int, dict[NodeFileAccessSlot, list[tuple[str, str]]]]:
    """Return the (path, item type) of the rows each of these nodes picks, by node id and slot of `model`.

    For nodes of many flows, with rows and picks in the recycle bin included: binning a
    flow bins them with it. What a slot gets is its flow's rows narrowed to these
    (`NodeFileAccessSlot.picked_access`). One query per slot; no ids, no query.
    """
    node_ids = set(node_ids)
    picks: dict[int, dict[NodeFileAccessSlot, list[tuple[str, str]]]] = {}
    if not node_ids:
        return picks
    for slot in NODE_FILE_ACCESS_SLOTS[model]:
        links, node_link, row_link = _pick_links(model, slot.pick_field)
        row = row_link.name
        for node_id, path, item_type in links.objects.filter(
            **{
                f"{node_link.attname}__in": node_ids,
                f"{row}__storage_file__org_id": F(f"{row}__graph__org_id"),
            }
        ).values_list(
            node_link.attname, f"{row}__storage_file__path", f"{row}__storage_file__item_type"
        ):
            picks.setdefault(node_id, {}).setdefault(slot, []).append((path, item_type))
    return picks


class FlowFilesOfRun:
    """A flow's Flow files as one run of the flow reads them.

    The rows are read once, and the picks of each slot once for all the flow's nodes,
    each on first use: a flow of many nodes costs one query for its rows and one per
    slot. Only the rows that give the flow anything are held (`live_flow_file_rows`).
    """

    def __init__(self, graph_id: int):
        self._graph_id = graph_id
        self._picked_row_ids: dict[tuple[type[Model], str], dict[int, list[int]]] = {}

    @cached_property
    def rows(self) -> list[FileAccessRow]:
        """Every row of the flow, as `access` resolves them."""
        return [flow_file_access_row(*columns) for _, columns in self._stored_by_row_id.values()]

    @cached_property
    def access(self) -> ResolvedAccess:
        """Every row of the flow, resolved: what the flow allows on each item.

        What an agent or task node of the flow gets is its surfaces where this allows too
        (`intersect`); a code node gets this at and under the rows it picks (`picked_access`).
        """
        return resolve_list(self.rows)

    def picked_access(self, node: Model, slot: NodeFileAccessSlot) -> ResolvedAccess:
        """What `node` gets through `slot` from the flow (`NodeFileAccessSlot.picked_access`)."""
        return slot.picked_access(self.access, self.picked_items(node, slot))

    @cached_property
    def columns_by_file_id(self) -> dict[int, tuple[str, str, int]]:
        """Every row of the flow as (path, item type, permissions), by the storage file it names.

        A file is a row of a flow once, so its id names the row.
        """
        return dict(self._stored_by_row_id.values())

    def picked_items(self, node: Model, slot: NodeFileAccessSlot) -> list[tuple[str, str]]:
        """The (path, item type) of each live row `node` picks through `slot`."""
        return [
            self._stored_by_row_id[row_id][1][:2]
            for row_id in self._picks_of(type(node), slot).get(node.pk, ())
            if row_id in self._stored_by_row_id
        ]

    def picked_file_ids(self, node: Model, slot: NodeFileAccessSlot) -> list[int]:
        """The storage files of the rows `node` picks through `slot`."""
        return self.picked_file_ids_by_node(type(node), slot).get(node.pk, [])

    def picked_file_ids_by_node(
        self, model: type[Model], slot: NodeFileAccessSlot
    ) -> dict[int, list[int]]:
        """The storage files of the rows each node of `model` in the flow picks through `slot`, by node id."""
        return {
            node_id: [
                self._stored_by_row_id[row_id][0]
                for row_id in row_ids
                if row_id in self._stored_by_row_id
            ]
            for node_id, row_ids in self._picks_of(model, slot).items()
        }

    @cached_property
    def _stored_by_row_id(self) -> dict[int, tuple[int, tuple[str, str, int]]]:
        """Each row's storage file id and (path, item type, permissions), by row id."""
        return {
            row_id: (storage_file_id, tuple(columns))
            for row_id, storage_file_id, *columns in live_flow_file_rows(
                self._graph_id
            ).values_list("pk", "storage_file_id", *FLOW_FILE_ROW_COLUMNS)
        }

    def _picks_of(self, model: type[Model], slot: NodeFileAccessSlot) -> dict[int, list[int]]:
        """The ids of the rows each node of `model` in the flow picks through `slot`, by node id."""
        key = (model, slot.pick_field)
        if key not in self._picked_row_ids:
            links, node_link, row_link = _pick_links(model, slot.pick_field)
            row_ids_by_node: dict[int, list[int]] = {}
            for node_id, row_id in links.objects.filter(
                **{f"{node_link.name}__graph_id": self._graph_id}
            ).values_list(node_link.attname, row_link.attname):
                row_ids_by_node.setdefault(node_id, []).append(row_id)
            self._picked_row_ids[key] = row_ids_by_node
        return self._picked_row_ids[key]
