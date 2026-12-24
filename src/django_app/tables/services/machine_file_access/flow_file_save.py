"""Saving a flow's Flow files: the whole list, validated, checked under the delegation ceiling, written."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property

from rbac.access.entity_permissions.resolver import _PrimaryKeys
from rest_framework.fields import Field
from rest_framework.relations import PrimaryKeyRelatedField
from tables.models import Graph, GraphStorageFilePermission, StorageFile
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.file_access_entries import (
    FileAccessRow,
    is_normalized_path,
)
from tables.services.machine_file_access.file_access_resolution import resolve_list
from tables.services.machine_file_access.flow_files import (
    FLOW_FILE_ACTIONS,
    FLOW_FILE_ROW_COLUMNS,
    NODE_FILE_ACCESS_SLOTS,
    FlowFilesOfRun,
    flow_file_access_row,
    flow_file_permissions,
    live_flow_file_rows,
)
from tables.services.machine_file_access.rows import _assert_fits

# The problems of one entry of the list: its position, and the messages by field.
FlowFileProblems = tuple[int, dict[str, list[str]]]

_FILE_LISTED_TWICE = "This file is already in the list."
# Stands for the `storage_file` of an entry that has no such key.
_NOT_SENT = object()
_NOT_FLOW_FILE_ACTIONS = f"Expected a list of these permissions: {', '.join(FLOW_FILE_ACTIONS)}."


@dataclass(frozen=True)
class FlowFileChanges:
    """What one save changed in a flow's Flow files, by storage file id.

    A row that gained one action and lost another is both in `widened` and in `narrowed`.
    """

    added: frozenset[int] = frozenset()
    removed: frozenset[int] = frozenset()
    widened: frozenset[int] = frozenset()
    narrowed: frozenset[int] = frozenset()

    def __bool__(self) -> bool:
        return bool(self.added or self.removed or self.widened or self.narrowed)


@dataclass(frozen=True)
class _StoredRow:
    """A stored row of the flow: its id, its bitmask, and itself as the ceiling reads it."""

    row_id: int
    permissions: int
    access_row: FileAccessRow


@dataclass(frozen=True)
class _Entry:
    """One entry of the list that names a file.

    Attributes:
        index: Its position in the list.
        raw_file_id: Its `storage_file` as sent; `_NOT_SENT` when the entry has no such key.
        file_id: The storage file it names; None when not sent or not written as an id.
        permissions: Its actions as a row's bitmask; None when they are not a list of
            flow file actions.
    """

    index: int
    raw_file_id: object
    file_id: int | None
    permissions: int | None


class FlowFileSave:
    """One save of a flow's whole list of Flow files: `[{"storage_file": 12, "actions": ["read"]}]`.

    The list replaces the stored rows, except the rows of files the saver cannot view:
    those stay exactly as stored. The list cannot name such a file (its id is answered as
    one that does not exist, row or not), and an entry whose `storage_file` is null (such
    a row, as the flow's detail shows it) is skipped.

    The stored rows and the saver's view of the files are read once, so the caller holds
    the flow's save lock (`lock_flow`) from before `validate` until `write` returns.

    Args:
        ceiling: The saver's delegation ceiling.
    """

    def __init__(self, graph: Graph, ceiling: MachineFileAccessCeiling):
        self._graph = graph
        self._ceiling = ceiling
        self._file_ids = _PrimaryKeys(StorageFile)
        self._viewable_files: dict[int, tuple[str, str]] = {}
        self._judged_file_ids: set[int] = set()

    def validate(self, rows_data: Sequence[Mapping]) -> list[FlowFileProblems]:
        """Return the problems of the list, in list order; nothing is written.

        An entry without `storage_file`, a file listed twice and actions a row cannot
        hold are problems. So is a file the saver may not name: one that does not exist,
        is in the recycle bin, belongs to another organization, or that they cannot view,
        whether or not it is a row of the flow. All four are told in the same words, also
        when listed twice, so none can be told from a missing file.
        """
        entries = self._entries(rows_data)
        nameable = self._nameable_file_ids(entry.file_id for entry in entries)
        problems: list[FlowFileProblems] = []
        listed: set[int] = set()
        for entry in entries:
            by_field: dict[str, list[str]] = {}
            if entry.raw_file_id is _NOT_SENT:
                by_field["storage_file"] = [str(Field.default_error_messages["required"])]
            elif entry.file_id not in nameable:
                # DRF's words for a primary key that names no row.
                by_field["storage_file"] = [
                    PrimaryKeyRelatedField.default_error_messages["does_not_exist"].format(
                        pk_value=entry.raw_file_id
                    )
                ]
            elif entry.file_id in listed:
                by_field["storage_file"] = [_FILE_LISTED_TWICE]
            if entry.permissions is None:
                by_field["actions"] = [_NOT_FLOW_FILE_ACTIONS]
            if by_field:
                problems.append((entry.index, by_field))
            listed.add(entry.file_id)
        return problems

    def write(self, rows_data: Sequence[Mapping]) -> FlowFileChanges:
        """Check a list `validate` found no problem in under the delegation ceiling, and store it.

        What the flow allows is resolved before and after the save on every row, rows of
        files the saver cannot view included: an action it newly allows, by a tick or by
        removing a row that closed its item, needs the saver's matching action
        (`assert_may_change_flow_files`). Unticking needs nothing.

        Raises:
            FlowFilesChangeDeniedError: The saver lacks one of them; nothing is written.
        """
        after = self._written(rows_data)
        viewable = self._viewable(self._stored)
        rows_before, rows_after = self._access_rows(after, viewable)
        self._ceiling.assert_may_change_flow_files(before=rows_before, after=rows_after)

        before = {
            file_id: row.permissions for file_id, row in self._stored.items() if file_id in viewable
        }
        kept = before.keys() & after.keys()
        changes = FlowFileChanges(
            added=frozenset(after.keys() - before.keys()),
            removed=frozenset(before.keys() - after.keys()),
            widened=frozenset(file_id for file_id in kept if after[file_id] & ~before[file_id]),
            narrowed=frozenset(file_id for file_id in kept if before[file_id] & ~after[file_id]),
        )
        if changes:
            self._assert_picks_fit(rows_before, rows_after, removed=changes.removed)
        rows = GraphStorageFilePermission.objects.filter(graph=self._graph)
        if changes.removed:
            # Deleted for good, and the nodes' picks of the rows with them.
            rows.filter(storage_file_id__in=changes.removed).delete()
        GraphStorageFilePermission.objects.bulk_update(
            [
                GraphStorageFilePermission(
                    pk=self._stored[file_id].row_id, permissions=after[file_id]
                )
                for file_id in changes.widened | changes.narrowed
            ],
            ["permissions"],
        )
        GraphStorageFilePermission.objects.bulk_create(
            GraphStorageFilePermission(
                graph=self._graph, storage_file_id=file_id, permissions=after[file_id]
            )
            for file_id in sorted(changes.added)
        )
        return changes

    def _assert_picks_fit(
        self,
        rows_before: list[FileAccessRow],
        rows_after: list[FileAccessRow],
        *,
        removed: frozenset[int],
    ) -> None:
        """Refuse a save after which a node's picks give it more entries than one credential holds.

        A row under a picked folder that closes an item becomes a Deny entry of every slot
        picking the folder. Only a slot whose picked result the save changes is measured,
        as a pick save measures only a slot it adds to. One query for the flow's rows and
        one per slot.

        Args:
            removed: The files whose rows the save removes; the picks of them go too.

        Raises:
            MachineFileAccessTooLargeError: A slot's picked result does not fit.
        """
        flow_files = FlowFilesOfRun(self._graph.pk)
        flow_before = resolve_list(rows_before)
        flow_after = resolve_list(rows_after)
        for model, slots in NODE_FILE_ACCESS_SLOTS.items():
            for slot in slots:
                for file_ids in flow_files.picked_file_ids_by_node(model, slot).values():
                    picked = {file_id: self._stored[file_id].access_row[:2] for file_id in file_ids}
                    picked_after = slot.picked_access(
                        flow_after,
                        [item for file_id, item in picked.items() if file_id not in removed],
                    )
                    if picked_after != slot.picked_access(flow_before, picked.values()):
                        _assert_fits(picked_after)

    def access_rows(
        self, rows_data: Sequence[Mapping]
    ) -> tuple[list[FileAccessRow], list[FileAccessRow]]:
        """Return the flow's rows before and after storing a list `validate` found no problem in.

        Before: every stored row. After: the list's rows, and every stored row of a file
        the saver cannot view, as stored (a save never writes those). Rows of files the
        saver cannot view are included, as the ceiling judges them and a run reads them.
        """
        return self._access_rows(self._written(rows_data), self._viewable(self._stored))

    def _access_rows(
        self, written: Mapping[int, int], viewable: Mapping[int, tuple[str, str]]
    ) -> tuple[list[FileAccessRow], list[FileAccessRow]]:
        """`access_rows` of the bitmasks a save writes (`_written`) and the files the saver can view."""
        return (
            [row.access_row for row in self._stored.values()],
            [
                *(
                    flow_file_access_row(*viewable[file_id], permissions)
                    for file_id, permissions in written.items()
                ),
                *(
                    row.access_row
                    for file_id, row in self._stored.items()
                    if file_id not in viewable
                ),
            ],
        )

    def _written(self, rows_data: Sequence[Mapping]) -> dict[int, int]:
        """The bitmask the save writes on each file, by id: only files the saver can view."""
        entries = self._entries(rows_data)
        viewable = self._viewable([*self._stored, *(entry.file_id for entry in entries)])
        return {entry.file_id: entry.permissions for entry in entries if entry.file_id in viewable}

    def pickable_file_ids(self, rows_data: Sequence[Mapping] | None) -> set[int]:
        """Return the files a node of the flow may pick once the save is stored: its rows the saver can view.

        Args:
            rows_data: The list the save stores; None when it carries none and the stored
                rows stay.
        """
        if rows_data is None:
            return self._stored.keys() & self._viewable(self._stored).keys()
        return set(self._written(rows_data))

    @cached_property
    def _stored(self) -> dict[int, _StoredRow]:
        """The flow's rows, by storage file id.

        Rows of files the saver cannot view included: the ceiling judges every row. Only
        the rows that give the flow anything (`live_flow_file_rows`), as the flow's run
        reads them; the save never writes another.
        """
        return {
            file_id: _StoredRow(row_id, permissions, flow_file_access_row(*columns))
            for file_id, row_id, permissions, *columns in live_flow_file_rows(
                self._graph.pk
            ).values_list("storage_file_id", "pk", "permissions", *FLOW_FILE_ROW_COLUMNS)
        }

    def _entries(self, rows_data: Sequence[Mapping]) -> list[_Entry]:
        """The entries of the list, but those whose `storage_file` is sent as null."""
        entries = []
        for index, row in enumerate(rows_data):
            raw_file_id = row.get("storage_file", _NOT_SENT)
            if raw_file_id is None:
                continue
            entries.append(
                _Entry(
                    index=index,
                    raw_file_id=raw_file_id,
                    file_id=(
                        None if raw_file_id is _NOT_SENT else self._file_ids._read_one(raw_file_id)
                    ),
                    permissions=_permissions_of(row.get("actions")),
                )
            )
        return entries

    def _nameable_file_ids(self, file_ids: Iterable[int | None]) -> set[int]:
        """The files among these and the flow's rows that the list may name.

        The saver can view them, and each is a row already or lies at a path a credential
        can grant.
        """
        viewable = self._viewable([*self._stored, *file_ids])
        return {
            file_id
            for file_id, (path, _) in viewable.items()
            if file_id in self._stored or is_normalized_path(path)
        }

    def _viewable(self, file_ids: Iterable[int | None]) -> dict[int, tuple[str, str]]:
        """The (path, item type) of the files the saver can view, among every id asked so far."""
        unjudged = {file_id for file_id in file_ids if file_id is not None} - self._judged_file_ids
        self._viewable_files.update(self._ceiling.viewable_files(unjudged))
        self._judged_file_ids |= unjudged
        return self._viewable_files


def _permissions_of(actions: object) -> int | None:
    if not isinstance(actions, list):
        return None
    try:
        return flow_file_permissions(actions)
    except ValueError:
        return None
