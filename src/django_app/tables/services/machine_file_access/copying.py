"""The file access a copy carries over: only what the copier may hand out."""

import copy
from collections.abc import Iterable, Sequence

from django.db.models import Model
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tables.services.machine_file_access.ceiling import (
    DroppedFileAccess,
    MachineFileAccessCeiling,
    _ceiling_for_user,
)
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.errors import _AttachedSurfacesCopyDeniedError
from tables.services.machine_file_access.rows import _FLAG_NAMES
from tables.services.machine_file_access.surface_rows import (
    _refusal_of_attaching,
    _surfaces_refused_anew,
)


class _FileAccessCopy:
    """The file access one copy carries over: only what the copier may hand out.

    One per copy, handed to everything the copy creates. Each machine the copy creates
    keeps the flags the copier holds and loses the others (`held_subset`); what it lost
    is collected in `dropped`, named after the node or surface it came from
    (`from_source`), and the copy returns it so its response can warn about it. A
    surface the copy attaches anew must give nothing the copier lacks, or the copy is
    refused: a shared surface cannot lose rows for one attachment.
    """

    def __init__(self, ceiling: MachineFileAccessCeiling):
        self._ceiling = ceiling
        self._source = ""
        self.dropped: list[DroppedFileAccess] = []
        self._refused_surface_ids: set[int] = set()
        self._judged_surface_ids: set[int] = set()

    @classmethod
    def for_user(cls, user, org_id: int) -> "_FileAccessCopy":
        """The copy made by `user` in `org_id`; no user holds nothing (`_ceiling_for_user`)."""
        return cls(_ceiling_for_user(user, org_id))

    def from_source(self, name: str) -> "_FileAccessCopy":
        """This same copy, reporting what it drops as dropped from the node or surface `name`."""
        # Shallow: the copy's `dropped` and its judged surfaces stay shared.
        scoped = copy.copy(self)
        scoped._source = name
        return scoped

    def rows_of(self, items: Iterable[Model]) -> list[tuple[int, FileAccessRow]]:
        """Return the rows of stored file access items to copy, each with its file's id.

        `items` have their `storage_file` loaded. A flag the copier does not hold is
        left unset and recorded in `dropped`; every row is copied.
        """
        return self.held_rows(
            (
                item.storage_file_id,
                (
                    item.storage_file.path,
                    item.storage_file.item_type,
                    *(getattr(item, name) for name in _FLAG_NAMES),
                ),
            )
            for item in items
        )

    def held_rows(
        self, rows: Iterable[tuple[int, FileAccessRow]]
    ) -> list[tuple[int, FileAccessRow]]:
        """Return the rows, each with its file's id, lowered to what the copier may hand out.

        As `rows_of`, for rows that are not stored items (a version's rows).
        """
        return self._held_rows_each([(self._source, list(rows))])[0]

    def _held_rows_each(
        self, groups: Sequence[tuple[str, list[tuple[int, FileAccessRow]]]]
    ) -> list[list[tuple[int, FileAccessRow]]]:
        """`held_rows` for several machines, each a (source, rows) pair, in one set of the ceiling's queries."""
        kept_by_group, dropped = self._ceiling._held_subsets(
            [(source, [row for _, row in rows]) for source, rows in groups]
        )
        self.dropped.extend(dropped)
        return [
            [(file_id, kept_row) for (file_id, _), kept_row in zip(rows, kept, strict=True)]
            for (_, rows), kept in zip(groups, kept_by_group, strict=True)
        ]

    def node_list(
        self, source: NodeStorageAccessList | None, org_id: int
    ) -> NodeStorageAccessList | None:
        """A new list with the rows of `source`, lowered to what the copier may hand out; None without rows.

        A row of a file outside `org_id` is never copied.
        """
        if source is None:
            return None
        copied = self.rows_of(
            source.storage_items.filter(storage_file__org_id=org_id).select_related("storage_file")
        )
        if not copied:
            return None
        access_list = NodeStorageAccessList.objects.create()
        NodeStorageAccessItem.objects.bulk_create(
            NodeStorageAccessItem(
                access_list=access_list,
                storage_file_id=file_id,
                **dict(zip(_FLAG_NAMES, flags, strict=True)),
            )
            for file_id, (_, _, *flags) in copied
        )
        return access_list

    def assert_may_attach(self, surfaces: Iterable[Model]) -> None:
        """Require the copier to hold every file action the surfaces give, before a copy attaches them.

        Each surface is judged once per copy, in one query for the ones not judged yet.

        Raises:
            _AttachedSurfacesCopyDeniedError: A surface gives an action the copier lacks;
                names every such surface, and their files each once.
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
