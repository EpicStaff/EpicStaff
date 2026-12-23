"""The file access a copy carries over: only what the copier may hand out."""

import copy
from collections.abc import Iterable, Mapping

from django.db.models import Model
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS, _FileAccessFlag
from tables.models import Graph, GraphStorageFilePermission, StorageFile
from tables.services.machine_file_access.ceiling import (
    DroppedFileAccess,
    MachineFileAccessCeiling,
    _ceiling_for_user,
)
from tables.services.machine_file_access.errors import _AttachedSurfacesCopyDeniedError
from tables.services.machine_file_access.file_access_entries import FileAccessRow
from tables.services.machine_file_access.flow_files import (
    NODE_FILE_ACCESS_SLOTS,
    add_picks,
    flow_file_access_row,
    flow_file_row_permissions,
)
from tables.services.machine_file_access.rows import _rows_of_items
from tables.services.machine_file_access.surface_rows import (
    _refusal_of_attaching,
    _surfaces_refused_anew,
)

# The picks of one node a copy creates: its model, its id, and by pick field the storage
# files of the rows its source picked.
NodePicksToCopy = tuple[type[Model], int, Mapping[str, Iterable[int]]]


class _FileAccessCopy:
    """The file access one copy outside a flow carries over: only what the copier may hand out.

    For an agent copied on the agent page and the surfaces it owns, which no flow caps.
    One per copy, handed to everything the copy creates. Each surface the copy creates
    keeps the flags the copier holds and loses the others; what it lost is collected in
    `dropped`, named after the surface it came from (`from_source`), and the copy returns
    it so its response can warn about it. A surface the copy attaches anew must give
    nothing the copier lacks, or the copy is refused: a shared surface cannot lose rows
    for one attachment.
    """

    def __init__(self, ceiling: MachineFileAccessCeiling):
        self._ceiling = ceiling
        self._source = ""
        self.dropped: list[DroppedFileAccess] = []
        self._refused_surface_ids: set[int] = set()
        self._judged_surface_ids: set[int] = set()
        # Whether the copier holds each (path, flag name) judged so far in this copy.
        self._judged_flags: dict[tuple[str, str], bool] = {}

    @classmethod
    def for_user(cls, user, org_id: int) -> "_FileAccessCopy":
        """The copy made by `user` in `org_id`; no user holds nothing (`_ceiling_for_user`)."""
        return cls(_ceiling_for_user(user, org_id))

    def from_source(self, name: str) -> "_FileAccessCopy":
        """This same copy, reporting what it drops as dropped from the surface `name`."""
        # Shallow: the copy's `dropped` and its judged surfaces stay shared.
        scoped = copy.copy(self)
        scoped._source = name
        return scoped

    def rows_of(self, items: Iterable[Model]) -> list[tuple[int, FileAccessRow]]:
        """Return the rows of stored file access items to copy, each with its file's id.

        `items` have their `storage_file` loaded. A flag the copier does not hold is
        left unset and recorded in `dropped`; every row is copied.
        """
        items = list(items)
        rows = list(
            zip((item.storage_file_id for item in items), _rows_of_items(items), strict=True)
        )
        (kept,), dropped = self._ceiling._held_subsets(
            [(self._source, [row for _, row in rows])], judged=self._judged_flags
        )
        self.dropped.extend(dropped)
        return [(file_id, kept_row) for (file_id, _), kept_row in zip(rows, kept, strict=True)]

    def assert_may_attach(self, surfaces: Iterable[Model]) -> None:
        """Require the copier to hold every file action the surfaces give, before a copy attaches them.

        Each surface is judged once per copy, in one query for the ones not judged yet.

        Raises:
            _AttachedSurfacesCopyDeniedError: A surface gives an action the copier lacks;
                names every such surface, and tells their files each once.
        """
        surfaces = list(surfaces)
        unjudged = {surface.pk for surface in surfaces} - self._judged_surface_ids
        self._refused_surface_ids |= _surfaces_refused_anew(self._ceiling, unjudged)
        self._judged_surface_ids |= unjudged
        refused = [surface for surface in surfaces if surface.pk in self._refused_surface_ids]
        if refused:
            raise _AttachedSurfacesCopyDeniedError(
                surface_names=[surface.name for surface in refused],
                refusal=_refusal_of_attaching(self._ceiling, {surface.pk for surface in refused}),
            )


class FlowFilesCopy:
    """The copy rule of Flow files: a new flow keeps each row with only the actions its creator holds.

    The one rule of a flow's copy and of a flow made from a version (also from the
    recycle bin). An action is held as giving it to a machine is judged (a folder: on the
    folder and everything inside it; Edit on a folder needs Edit and Create), every row
    in one ceiling question. Every row is created, also one left with no action: it
    closes its item to the folder row above it, and lowering an action only ever closes
    more. The picks of the new nodes follow the rows. Since every row is lowered to what
    the creator holds, an agent or task node of the new flow gets nothing they lack,
    whatever its surfaces ask: its surfaces are copied as they are.

    What was dropped is in `dropped`, for the response's warnings: one entry per file or
    folder the creator can view, and one entry for all those they cannot view, which
    names and counts none of them.
    """

    def __init__(self, ceiling: MachineFileAccessCeiling):
        self._ceiling = ceiling
        self._row_ids_by_file_id: dict[int, int] = {}
        self.dropped: list[DroppedFileAccess] = []

    @classmethod
    def for_user(cls, user, org_id: int) -> "FlowFilesCopy":
        """The copy made by `user` in `org_id`; no user holds nothing (`_ceiling_for_user`)."""
        return cls(_ceiling_for_user(user, org_id))

    def copy_rows(self, permissions_by_file_id: Mapping[int, int], into: Graph) -> None:
        """Create the rows of the new flow `into`, each lowered to what the creator holds.

        Args:
            permissions_by_file_id: The source's rows, their permissions by storage file.
                A file that is not a live file of `into`'s organization is left out.

        Three queries: the files, the ceiling's question, the creator's view of the files
        that lost an action; and one to create the rows.
        """
        files = {
            file_id: (path, item_type)
            for file_id, path, item_type in StorageFile.objects.filter(
                org_id=into.org_id, pk__in=list(permissions_by_file_id)
            ).values_list("pk", "path", "item_type")
        }
        file_ids = sorted(files)
        source_rows = [
            flow_file_access_row(*files[file_id], permissions_by_file_id[file_id])
            for file_id in file_ids
        ]
        # What `_held_subsets` reports names every file; `_report_dropped` names viewable ones only.
        (kept_rows,), _ = self._ceiling._held_subsets([("", source_rows)])
        kept = {
            file_id: flow_file_row_permissions(kept_row)
            for file_id, kept_row in zip(file_ids, kept_rows, strict=True)
        }
        self._report_dropped(
            {
                file_id: (source_row, kept_row)
                for file_id, source_row, kept_row in zip(
                    file_ids, source_rows, kept_rows, strict=True
                )
                if kept[file_id] != permissions_by_file_id[file_id]
            }
        )
        created = GraphStorageFilePermission.objects.bulk_create(
            GraphStorageFilePermission(graph=into, storage_file_id=file_id, permissions=permissions)
            for file_id, permissions in kept.items()
        )
        self._row_ids_by_file_id = {row.storage_file_id: row.pk for row in created}

    def copy_picks(self, nodes: Iterable[NodePicksToCopy]) -> None:
        """Give the new nodes the picks of their sources, of the rows `copy_rows` created.

        One query per pick field of the nodes' models that gets a pick.
        """
        row_ids: dict[tuple[type[Model], str], dict[int, list[int]]] = {}
        for model, node_id, picked_file_ids in nodes:
            for slot in NODE_FILE_ACCESS_SLOTS.get(model, ()):
                kept = [
                    self._row_ids_by_file_id[file_id]
                    for file_id in dict.fromkeys(picked_file_ids.get(slot.pick_field, ()))
                    if file_id in self._row_ids_by_file_id
                ]
                if kept:
                    row_ids.setdefault((model, slot.pick_field), {})[node_id] = kept
        for (model, pick_field), row_ids_by_node_id in row_ids.items():
            add_picks(model, pick_field, row_ids_by_node_id)

    def _report_dropped(self, lowered: Mapping[int, tuple[FileAccessRow, FileAccessRow]]) -> None:
        """Record what each lowered row lost: by name when the creator can view its file, else together."""
        viewable = self._ceiling.viewable_files(lowered)
        for file_id, (source_row, kept_row) in lowered.items():
            if file_id in viewable:
                self.dropped.append(
                    DroppedFileAccess.for_flow_files(
                        path=source_row[0], flags=_lost_flags(source_row, kept_row)
                    )
                )
        if lowered.keys() - viewable.keys():
            self.dropped.append(DroppedFileAccess.for_flow_files(path="", flags=(), hidden=True))


def _lost_flags(source_row: FileAccessRow, kept_row: FileAccessRow) -> tuple[_FileAccessFlag, ...]:
    return tuple(
        flag
        for flag, before, after in zip(FILE_ACCESS_FLAGS, source_row[2:], kept_row[2:], strict=True)
        if before != after
    )
