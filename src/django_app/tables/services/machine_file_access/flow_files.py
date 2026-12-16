"""Flow files: the rows of a flow's `GraphStorageFilePermission` and the node fields picking them.

A row holds a bitmask of four actions (List, View, Edit, Delete as the `Permission` bits
`LIST`, `READ`, `UPDATE`, `DELETE`); the wire carries them as the role action codes.
"""

from dataclasses import dataclass

from agents.models.surface_models import StorageAccess
from django.db.models import Model
from rbac.access.bitmask import actions_to_bitmask, bitmask_to_actions
from tables.models import GraphStorageFilePermission
from tables.models.graph_models import (
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    FileExtractorNode,
    PythonNode,
    WebhookTriggerNode,
)
from tables.services.machine_file_access.compiler import FileAccessRow

# The action codes of a row, in the order of the flags of a `FileAccessRow`
# (can_list, can_view, can_edit, can_delete).
FLOW_FILE_ACTIONS: tuple[str, ...] = ("list", "read", "update", "delete")

FLOW_FILE_PERMISSIONS: int = actions_to_bitmask(list(FLOW_FILE_ACTIONS))

_FLAG_BITS: tuple[int, ...] = tuple(actions_to_bitmask([action]) for action in FLOW_FILE_ACTIONS)

_VIEW_PERMISSION: int = actions_to_bitmask(["read"])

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
    """A flow file row as the compiler and the ceiling read it: a set bit allows, a clear one is unset."""
    return (
        path,
        item_type,
        *(StorageAccess.ALLOW if permissions & bit else StorageAccess.UNSET for bit in _FLAG_BITS),
    )


def flow_file_rows(graph_id: int) -> list[tuple[int, FileAccessRow]]:
    """`(storage_file_id, row)` for each live row of the flow, in one query."""
    return [
        (storage_file_id, flow_file_access_row(*columns))
        for storage_file_id, *columns in GraphStorageFilePermission.objects.filter(
            graph_id=graph_id
        ).values_list("storage_file_id", *FLOW_FILE_ROW_COLUMNS)
    ]


@dataclass(frozen=True)
class NodeFileAccessSlot:
    """One machine of a node: the field picking its flow's rows and the code it runs.

    Attributes:
        pick_field: The node's many-to-many field to `GraphStorageFilePermission`.
        code_fields: Nested PythonCode fields of the node that hold the code.
        view_only: The machine only ever reads: it gets View of a picked row and nothing else.
    """

    pick_field: str
    code_fields: tuple[str, ...]
    view_only: bool

    def access_row(self, path: str, item_type: str, permissions: int) -> FileAccessRow:
        """A row of Flow files as this machine gets it by picking it: View alone when it only reads."""
        if self.view_only:
            permissions &= _VIEW_PERMISSION
        return flow_file_access_row(path, item_type, permissions)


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


def picked_rows(node: Model, slot: NodeFileAccessSlot) -> list[FileAccessRow]:
    """The rows of its flow's Flow files `node` picks through `slot`, as its machine gets them, in one query."""
    picks = getattr(node, slot.pick_field)
    return [slot.access_row(*columns) for columns in picks.values_list(*FLOW_FILE_ROW_COLUMNS)]
