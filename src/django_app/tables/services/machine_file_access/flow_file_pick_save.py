"""Saving the picks of a flow's nodes: validated, checked under the delegation ceiling, written."""

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from functools import cached_property

from django.db.models import F, Model
from tables.models import GraphStorageFilePermission
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.compiler import FileAccessRow, _entry_path
from tables.services.machine_file_access.file_access_resolution import (
    ResolvedAccess,
    resolve_list,
)
from tables.services.machine_file_access.flow_files import (
    FLOW_FILE_ROW_COLUMNS,
    NodeFileAccessSlot,
    flow_file_access_row,
)
from tables.services.machine_file_access.rows import _assert_fits

# Where a save of several nodes of one flow (the flow bulk save) keeps its
# `FlowFilePickSave`: the serializer context its node serializers share.
FLOW_FILE_PICK_SAVE_CONTEXT_KEY = "flow_file_pick_save"


@dataclass(frozen=True)
class _FlowFileRow:
    """A stored row of the flow: its id, and its `FLOW_FILE_ROW_COLUMNS`."""

    row_id: int
    columns: tuple[str, str, int]


@dataclass(frozen=True)
class FlowFilePickChange:
    """What a save does to the picks of one slot of a node, by id of the picked rows.

    Attributes:
        row_ids_after: Every row the slot picks once the change is stored.
    """

    slot: NodeFileAccessSlot
    added_row_ids: frozenset[int] = frozenset()
    removed_row_ids: frozenset[int] = frozenset()
    row_ids_after: frozenset[int] = frozenset()

    def write(self, node: Model) -> None:
        """Store the change on `node`, which holds the slot."""
        picks = getattr(node, self.slot.pick_field)
        if self.removed_row_ids:
            picks.remove(*self.removed_row_ids)
        if self.added_row_ids:
            picks.add(*self.added_row_ids)


class FlowFilePickSave:
    """One save's picks for the nodes of one flow: per slot `[12, 15]`, the storage file of each picked row.

    A pick names a row of the flow's Flow files the saver can view. The list replaces
    the slot's picks, except the picks of files the saver cannot view: those stay
    exactly as stored, whatever the list holds. Picking is a grant: what the node gets
    from the flow through its picks after the save and did not before
    (`NodeFileAccessSlot.picked_access`) needs the saver's actions
    (`MachineFileAccessCeiling.assert_may_pick`); a picked folder gives what the rows
    inside it allow too. Dropping a pick needs nothing.

    The flow's rows are read once, by the first `check`, so the caller holds the flow's
    save lock (`lock_flow`) from before that until the last change is written, and
    stores the Flow files the save carries before.

    Args:
        ceiling: The saver's delegation ceiling.
        pickable_file_ids: The files of the flow's rows the saver can view once the
            save has stored its Flow files, for a save that validates its picks before
            it stores them (`FlowFileSave.pickable_file_ids`). Left out, the stored
            rows are read.
    """

    def __init__(
        self,
        graph_id: int,
        ceiling: MachineFileAccessCeiling,
        pickable_file_ids: Callable[[], Collection[int]] | None = None,
    ):
        self._graph_id = graph_id
        self._ceiling = ceiling
        self._pickable_file_ids = pickable_file_ids

    def unpickable(self, file_ids: Iterable[int]) -> list[int]:
        """Return the files among these the save may not pick, in the order given.

        A file that is no row of the flow, and a row's file the saver cannot view. Told
        together, so neither can be told from a file that does not exist.
        """
        file_ids = list(file_ids)
        if not file_ids:
            return []
        if self._pickable_file_ids is not None:
            pickable = self._pickable_file_ids()
        else:
            pickable = self._rows.keys() & self._viewable_file_ids
        return [file_id for file_id in file_ids if file_id not in pickable]

    def check(
        self, node: Model | None, slot: NodeFileAccessSlot, file_ids: Collection[int]
    ) -> FlowFilePickChange:
        """Check the list a save gives one slot of a node, and return what storing it changes.

        Runs before anything of the node is written.

        Args:
            node: The stored node; None when the save creates it.
            file_ids: The list, none of it `unpickable`.

        Raises:
            FlowFilePickDeniedError: The saver lacks an action a new pick gives the node.
            MachineFileAccessTooLargeError: The slot's picks do not fit one credential.
        """
        stored_row_ids = (
            set() if node is None else {row.pk for row in getattr(node, slot.pick_field).all()}
        )
        if not stored_row_ids and not file_ids:
            return FlowFilePickChange(slot)
        rows = self._rows
        stored = {file_id for file_id, row in rows.items() if row.row_id in stored_row_ids}
        # A pick of a file the saver cannot view is not theirs to change.
        kept_unseen = stored - self._viewable_file_ids if stored else set()
        after = set(file_ids) | kept_unseen
        added = after - stored
        if added:
            self._ceiling.assert_may_pick(
                before=self._picked_access(slot, stored),
                after=self._picked_access(slot, after),
                picks={
                    _entry_path(path, item_type): item_type
                    for path, item_type, _ in (rows[file_id].columns for file_id in added)
                },
            )
            _assert_fits(self._access_rows(slot, after))
        after_row_ids = {rows[file_id].row_id for file_id in after}
        return FlowFilePickChange(
            slot,
            added_row_ids=frozenset(after_row_ids - stored_row_ids),
            # Also a pick of a row that is no longer one of this flow.
            removed_row_ids=frozenset(stored_row_ids - after_row_ids),
            row_ids_after=frozenset(after_row_ids),
        )

    def _access_rows(
        self, slot: NodeFileAccessSlot, file_ids: Iterable[int]
    ) -> list[FileAccessRow]:
        return [slot.access_row(*self._rows[file_id].columns) for file_id in sorted(file_ids)]

    def _picked_access(self, slot: NodeFileAccessSlot, file_ids: Iterable[int]) -> ResolvedAccess:
        """What the slot gets from the flow through picks of these files' rows."""
        return slot.picked_access(
            self._flow_access, [self._rows[file_id].columns[:2] for file_id in file_ids]
        )

    @cached_property
    def _flow_access(self) -> ResolvedAccess:
        """Every row of the flow, rows of files the saver cannot view included, resolved."""
        return resolve_list(flow_file_access_row(*row.columns) for row in self._rows.values())

    @cached_property
    def _rows(self) -> dict[int, _FlowFileRow]:
        """The flow's rows as stored now, by storage file id.

        A row naming another organization's file gives the flow nothing and is left out,
        as the flow's run leaves it out (`FlowFilesOfRun`): it is no row a node may pick.
        """
        return {
            file_id: _FlowFileRow(row_id, tuple(columns))
            for file_id, row_id, *columns in GraphStorageFilePermission.objects.filter(
                graph_id=self._graph_id, storage_file__org_id=F("graph__org_id")
            ).values_list("storage_file_id", "pk", *FLOW_FILE_ROW_COLUMNS)
        }

    @cached_property
    def _viewable_file_ids(self) -> set[int]:
        """The files of the flow's rows the saver can view."""
        return set(self._ceiling.viewable_files(self._rows))
