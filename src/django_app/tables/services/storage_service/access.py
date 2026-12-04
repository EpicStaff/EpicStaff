"""What the caller may do at the storage paths of the active organization."""

from collections.abc import Iterable
from typing import NamedTuple

from django.db.models import Exists, F, OuterRef, QuerySet
from django.db.models.lookups import Exact
from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import applicable_actions_for
from rbac.access.entity_permissions.errors import (
    DeniedEntity,
    EntityPermissionDeniedError,
    _denied_entities,
)
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission
from tables.import_export.utils import clean_base_name
from tables.models import StorageFile
from tables.services.storage_service.naming import ensure_unique_file_name

_FOLDER = "folder"


def _folder_form(path: str) -> str:
    """Return `path` as storage holds a folder: ending with "/", the root as ""."""
    name = path.rstrip("/")
    return f"{name}/" if name else ""


def _folder_above(path: str) -> str:
    """Return the folder `path` lies in, in folder form."""
    return _folder_form(path.rstrip("/").rpartition("/")[0])


class _Appearance(NamedTuple):
    """How an item shows in a listing of the folder it lies in."""

    viewable: bool
    # A folder the caller cannot view, shown by name only on the way to a viewable item.
    limited: bool
    # A folder the caller may put things into and sees nothing inside of.
    upload_only: bool
    # A listing of its folder shows it: the caller knows the item is there.
    shown: bool


_SEEN_IN_FULL = _Appearance(viewable=True, limited=False, upload_only=False, shown=True)


class StorageAccess:
    """What the caller may do at storage paths; the one place a storage operation asks the resolver.

    The endpoints' one table of actions is `StorageAPIView.rbac_action_map`: the action the
    resource-type gate asks of the caller is the action each operation asks here of the
    item it works on (View to read, Export to download or copy out, Edit to rename or
    move, Delete). An operation that puts something into a folder (a new folder, an
    upload, the destination of a move or a copy) asks Create of that folder; replacing a
    file by an upload asks Edit of the file.

    Every path reaches the resolver in the form `StorageFile.path` holds it: a stored
    item by its row's own path, a folder nothing is stored at ending with "/". A request
    path without a final "/" means the file there, else the folder, as the storage
    manager reads it; one ending with "/" means the folder only.

    An item the caller cannot view is answered like a missing one; one they can view but
    lack the action on is refused by name.

    Args:
        resolver: The caller's resolver of the request. It keeps the role's file rules
            for the request, so an instance serves one request only.
    """

    def __init__(self, resolver: EntityPermissionResolver):
        self._resolver = resolver
        self._kind = kind_for("file")
        self._appearance_by_path: dict[str, _Appearance] = {}
        self._pass_through_by_folder: dict[str, set[str]] = {}

    def items(
        self, paths: Iterable[str], action: Permission, *, with_contents: bool = False
    ) -> dict[str, StorageFile]:
        """Return the stored item at each path the caller can view, requiring `action` on all of them.

        A path without a final "/" names the file at it, else the folder; of the two, the
        one the caller can view. The operation must then act on the returned row's own
        `path`, so it reaches the item that was checked.

        All or nothing: one refusal names every viewable item that lacks the action. A
        path with nothing stored at it, or with an item the caller cannot view, is left
        out of the result and refused nowhere, so the endpoint answers it as it answers
        a missing path.

        Args:
            paths: Paths as a request names them.
            with_contents: Require `action` on everything inside each folder too.

        Raises:
            EntityPermissionDeniedError: An item, or something inside a folder, lacks
                `action`. Names the items the caller can view and counts the others.
        """
        found = self._viewable_items_at(paths)
        denied: list[DeniedEntity] = []
        refused_count = hidden_count = 0
        for row in {row.pk: row for row in found.values()}.values():
            if not self._holds(self._resolver.mask_of(self._kind, row), action):
                refused_count += 1
                denied += self._denied(row, action)
            if with_contents and row.item_type == _FOLDER:
                named, refused_inside, hidden_inside = self._refused_inside(row, action)
                denied += named
                refused_count += refused_inside
                hidden_count += hidden_inside
        if refused_count:
            raise EntityPermissionDeniedError(denied=denied, hidden_denied_count=hidden_count)
        return found

    def require_create_in(self, *folder_paths: str) -> None:
        """Require Create in every folder at `folder_paths`, stored or not; "" is the root.

        All or nothing: one refusal names every refused folder the caller can view.

        Raises:
            EntityPermissionDeniedError: The caller may not put anything into one of
                the folders. A folder is named only when the caller can view it.
        """
        folders = dict.fromkeys(_folder_form(folder_path) for folder_path in folder_paths)
        refused = [folder for folder in folders if not self.holds(folder, Permission.CREATE)]
        if not refused:
            return
        named = [
            entry
            for row in self._resolver.with_actions(
                self._kind, StorageFile.objects.filter(path__in=refused)
            ).order_by("path")
            if self._holds(self._resolver.mask_of(self._kind, row), Permission.READ)
            for entry in self._denied(row, Permission.CREATE)
        ]
        raise EntityPermissionDeniedError(denied=named)

    def clear_path(
        self, path: str, *, is_folder: bool, exact_name: bool = False, into: bool = False
    ) -> str:
        """Return where an item written to `path` goes, around the items the caller does not know of.

        A write into a folder the caller does not know of must answer as if nothing were
        there. Walking down from the root, the first name taken by an item the caller
        cannot view, pass through or upload into stays with that item, and the caller's
        write goes to the first free "#N" name next to it, the rest of `path` below it
        unchanged. The "#N" name is all the answer tells about that item. A name the
        caller knows of is left as it is, for the operation to answer.

        A write into a folder the caller does not know of goes to the first "#N" folder
        next to it they can view and create in, if there is one, so that writes aimed at
        one folder land together, as they would in a missing one. An item the write makes
        always gets a fresh number: an existing one would refuse it where a missing name
        takes it.

        Args:
            path: A path as a request names it, without a final "/".
            is_folder: The item written at `path` is a folder: then a file of its name
                takes the name too.
            exact_name: The write needs the name free of a file and a folder alike, as a
                rename does; otherwise a file is kept from its name only by a file.
            into: `path` is the folder the write goes into (the destination of a move
                or a copy, the target folder of an archive), not an item it makes.
        """
        names = path.rstrip("/").split("/")
        prefixes = ["/".join(names[:depth]) for depth in range(1, len(names) + 1)]
        stored = self._stored_paths(
            {form for prefix in prefixes for form in (prefix, f"{prefix}/")}
        )
        for depth, prefix in enumerate(prefixes, start=1):
            # Every name above the item is a folder the write goes into.
            goes_into = into or depth < len(prefixes)
            as_folder = is_folder or goes_into
            either_form = as_folder or (exact_name and depth == len(prefixes))
            taking = [prefix, f"{prefix}/"] if either_form else [prefix]
            if any(
                stored_path in stored and not self.appearance(stored_path).shown
                for stored_path in taking
            ):
                free_name = self._free_name(prefix, as_folder=as_folder, reuse=goes_into)
                return "/".join([free_name, *names[depth:]])
        return path

    def holds(self, path: str, action: Permission) -> bool:
        """Return whether the caller holds `action` at `path`, written as storage holds it."""
        return self._holds(self._resolver.file_mask_for_path(path), action)

    # NOTE: private until its public name is approved; every storage response asks it.
    def _actions_allowed_at(self, path: str) -> list[str]:
        """Return the codes of the caller's actions at `path`, written as storage holds it,
        in catalog order: what `entity_actions_allowed` tells on the item there.

        Read from the rules this access already holds, so no query per item. Only a
        folder tells Create: a file is created in its folder, never asked of the file.
        An item the caller cannot view tells Create at most: a drop box, else nothing.
        """
        mask = self._resolver.file_mask_for_path(path)
        if not self._holds(mask, Permission.READ):
            # Not left to the rule invariant (every other action needs View): an item
            # shown by name only must never tell more than that it takes uploads.
            mask &= int(Permission.CREATE)
        on_folder = path == "" or path.endswith("/")
        holdable = int(self._kind._rule_actions(on_folder=on_folder))
        return bitmask_to_actions(
            mask & holdable, applicable=applicable_actions_for(self._kind.resource_type)
        )

    def appearance(self, path: str) -> _Appearance:
        """Return how the item at `path`, written as storage holds it, shows in a listing."""
        appearance = self._appearance_by_path.get(path)
        if appearance is None:
            appearance = self._appearance_by_path[path] = self._appearance_of(path)
        return appearance

    def viewable(self, rows: QuerySet) -> QuerySet:
        """Narrow `rows` of `StorageFile` to the ones the caller can view, inside the database.

        A row in the recycle bin is judged as if nothing were in the bin: by its own
        rule, else the nearest folder rule above it (a binned folder's too), else the
        Default Actions. A stored row is judged as everywhere else.
        """
        return self._resolver.accessible(self._kind, Permission.READ, rows, include_binned=True)

    # NOTE: private until its public name is approved; the storage bin counts with it.
    def _marked_viewable(self, rows: QuerySet) -> QuerySet:
        """`rows` each with `viewable`: whether `viewable` keeps the row, judged alike."""
        read = int(Permission.READ)
        return self._resolver.with_actions(self._kind, rows, include_binned=True).annotate(
            viewable=Exact(F(_MASK_ANNOTATION).bitand(read), read)
        )

    # NOTE: private until its public name is approved; search and files by id ask it.
    def _viewable_stored(self, rows: QuerySet) -> QuerySet:
        """`viewable` for rows outside the recycle bin: no row is judged as if restored, so
        no batch is looked up for any of them."""
        return self._resolver.accessible(self._kind, Permission.READ, rows)

    def purgeable(self, entries: QuerySet) -> QuerySet:
        """Narrow top-level storage bin `entries` to those the caller may purge, in the database.

        The caller must hold View and Delete on the entry and on everything deleted with
        it, each judged as if restored, so whoever causes a purge may be told the name of
        every entry it takes.
        """
        purge = int(Permission.DELETE | Permission.READ)
        taken_along = StorageFile.deleted_objects.filter(
            org_id=OuterRef("org_id"),
            soft_delete_batch=OuterRef("soft_delete_batch"),
            path__startswith=OuterRef("path"),
        )
        lacking = self._resolver.with_actions(self._kind, taken_along, include_binned=True).exclude(
            Exact(F(_MASK_ANNOTATION).bitand(purge), purge)
        )
        return entries.exclude(Exists(lacking))

    def _appearance_of(self, path: str) -> _Appearance:
        mask = self._resolver.file_mask_for_path(path)
        if self._holds(mask, Permission.READ):
            return _SEEN_IN_FULL
        # Only a folder passes the way on or takes uploads; a folder row stored without
        # its final "/" is drift, and the resolver lets it decide for itself only.
        is_folder = path.endswith("/")
        folder = _folder_above(path)
        limited = is_folder and path in self._pass_through_folders_in(folder)
        upload_only = is_folder and self._resolver.is_drop_box(mask)
        # A drop box shows only where its folder is seen in full (the root always is):
        # inside a drop box, or a folder the caller only passes through, nothing shows
        # but the way to viewable items.
        in_a_viewable_folder = not folder or self.appearance(folder).viewable
        return _Appearance(
            viewable=False,
            limited=limited,
            upload_only=upload_only,
            shown=limited or (upload_only and in_a_viewable_folder),
        )

    def _pass_through_folders_in(self, folder: str) -> set[str]:
        paths = self._pass_through_by_folder.get(folder)
        if paths is None:
            paths = self._pass_through_by_folder[folder] = self._resolver.pass_through_folder_paths(
                folder
            )
        return paths

    def _stored_paths(self, paths: set[str]) -> set[str]:
        """Return which of `paths` hold an item of the organization, viewable or not."""
        rows = self._resolver.with_actions(self._kind, StorageFile.objects.filter(path__in=paths))
        return set(rows.values_list("path", flat=True))

    def _free_name(self, path: str, *, as_folder: bool, reuse: bool) -> str:
        """Return the "#N" variant of `path` a write goes to instead.

        With `reuse`, for a folder the write goes into, the first "#N" folder the caller
        can view and create in; otherwise, and when there is none, the first free number.
        """
        siblings = self._stored_paths_in(_folder_above(path))
        if reuse:
            reusable = self._first_numbered_folder_to_write_into(path, siblings)
            if reusable is not None:
                return reusable
        return ensure_unique_file_name(f"{path}/" if as_folder else path, siblings).rstrip("/")

    def _first_numbered_folder_to_write_into(self, path: str, siblings: list[str]) -> str | None:
        base = clean_base_name(path.rpartition("/")[2])
        numbered = []
        for sibling in siblings:
            sibling_name = sibling.rstrip("/").rpartition("/")[2]
            head, separator, number = sibling_name.rpartition(" #")
            if sibling.endswith("/") and separator and head == base and number.isdigit():
                numbered.append((int(number), sibling))
        return next(
            (
                sibling.rstrip("/")
                for _, sibling in sorted(numbered)
                if self.appearance(sibling).viewable and self.holds(sibling, Permission.CREATE)
            ),
            None,
        )

    def _stored_paths_in(self, folder: str) -> list[str]:
        rows = self._resolver.with_actions(
            self._kind, StorageFile.objects.filter(parent_path=folder)
        )
        return list(rows.values_list("path", flat=True))

    def _viewable_items_at(self, paths: Iterable[str]) -> dict[str, StorageFile]:
        """Return the stored item each path names, where the caller can view it, in one query."""
        names = {path: path.rstrip("/") for path in paths}
        candidates = {form for name in names.values() for form in (name, f"{name}/")}
        stored = {
            row.path: row
            for row in self._resolver.with_actions(
                self._kind, StorageFile.objects.filter(path__in=candidates)
            )
        }
        found = {}
        for path, name in names.items():
            # A path ending with "/" names the folder only; any other path the file at it,
            # else the folder, as the storage manager reads a path. A form the caller
            # cannot view is passed over as if nothing were stored there, so a hidden file
            # never stands in front of a viewable folder of its name.
            forms = [f"{name}/"] if path.endswith("/") else [name, f"{name}/"]
            row = next(
                (
                    stored[form]
                    for form in forms
                    if form in stored
                    and self._holds(
                        self._resolver.mask_of(self._kind, stored[form]), Permission.READ
                    )
                ),
                None,
            )
            if row is not None:
                found[path] = row
        return found

    def _refused_inside(
        self, folder: StorageFile, action: Permission
    ) -> tuple[list[DeniedEntity], int, int]:
        """Return the refusals of the viewable items inside `folder` that lack `action`,
        how many items inside lack it, and how many of those the caller cannot view.

        One query: the items inside that lack the action, each with the caller's actions.
        """
        inside = StorageFile.objects.filter(path__startswith=_folder_form(folder.path)).exclude(
            pk=folder.pk
        )
        lacking = list(
            self._resolver.with_actions(self._kind, inside)
            .exclude(Exact(F(_MASK_ANNOTATION).bitand(int(action)), int(action)))
            .order_by("path")
        )
        viewable_lacking = [
            row
            for row in lacking
            if self._holds(self._resolver.mask_of(self._kind, row), Permission.READ)
        ]
        denied = [entry for row in viewable_lacking for entry in self._denied(row, action)]
        return denied, len(lacking), len(lacking) - len(viewable_lacking)

    def _denied(self, row: StorageFile, action: Permission) -> list[DeniedEntity]:
        missing = int(action) & ~self._resolver.mask_of(self._kind, row)
        return _denied_entities(self._kind, row.pk, row.name, missing, item=row)

    @staticmethod
    def _holds(mask: int, action: Permission) -> bool:
        return mask & int(action) == int(action)
