from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from agents.models.surface_models import StorageAccess
from rbac.access.entity_permissions.errors import DeniedEntity, _denied_entities
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, FILE_ACCESS_FLAGS
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE, kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.errors import MachineFileAccessDeniedError

_FOLDER = "folder"

# Edit or delete on a folder row reaches every file and folder inside it, so the saver
# must hold that action on all of them (spec 8.2). List and view on a folder are decided
# by the folder alone.
_FLAGS_REACHING_INSIDE_A_FOLDER = frozenset({"can_edit", "can_delete"})


@dataclass(frozen=True)
class DroppedFileAccess:
    """The flags of one file access row a copy left unset, because the copier does not hold them.

    Attributes:
        path: The file or folder of the row, as `StorageFile.path` holds it.
        flags: The dropped flags' field names (`can_list`, `can_view`, ...), in row order.
    """

    path: str
    flags: tuple[str, ...]


@dataclass(frozen=True)
class _Granted:
    """What the rows of one path allow: the path's item type and its allowed flags."""

    item_type: str
    flags: frozenset[str]


@dataclass(frozen=True)
class _Shortfall:
    """What the saver lacks for the allowed flags of one path.

    Attributes:
        flags: The allowed flags the saver may not hand out.
        missing: The actions lacking on the path itself, as a bit mask.
        lacking_inside: How many items inside a folder lack an action one of the flags
            reaches them with.
    """

    flags: frozenset[str]
    missing: int
    lacking_inside: int


class MachineFileAccessCeiling:
    """The delegation ceiling: a machine gets only the file actions its configurer holds (spec 8.2).

    List and view need View on the file or folder; edit needs Edit, and Create on a
    folder; delete needs Delete. Edit or delete on a folder also needs that action on
    everything inside it, hidden items counted. Deny and unset need nothing.

    A row is a `FileAccessRow`. Rows of one path are read together: a flag counts as
    given when any of them allows it, whatever another one denies, so rows combined from
    several lists are never under-checked.
    """

    def __init__(self, resolver: EntityPermissionResolver):
        self._resolver = resolver

    def assert_may_set(
        self, *, before: Iterable[FileAccessRow], after: Iterable[FileAccessRow]
    ) -> None:
        """Require the saver to hold every flag `after` allows that `before` did not.

        Only rows added or widened are checked: a flag already allowed before keeps
        saving even if the saver lost the action since.

        Raises:
            MachineFileAccessDeniedError: A newly allowed flag needs an action the saver
                lacks; every such file is named or counted, all or nothing.
        """
        allowed_before = _granted_by_path(before)
        widened = {}
        for path, granted in _granted_by_path(after).items():
            already = allowed_before.get(path)
            new_flags = granted.flags - (already.flags if already is not None else frozenset())
            if new_flags:
                widened[path] = _Granted(granted.item_type, new_flags)
        shortfalls = self._shortfalls(widened)
        if shortfalls:
            raise self._denial(shortfalls)

    def assert_holds_all(self, rows: Iterable[FileAccessRow]) -> None:
        """Require the saver to hold every flag the rows allow: the code running under them changes.

        Raises:
            MachineFileAccessDeniedError: As `assert_may_set`.
        """
        self.assert_may_set(before=(), after=rows)

    def held_subset(
        self, rows: Iterable[FileAccessRow]
    ) -> tuple[list[FileAccessRow], list[DroppedFileAccess]]:
        """Return the rows with every allowed flag the saver does not hold set to unset.

        For a copy, which keeps what the copier may hand out and reports the rest. Deny
        flags are always kept: dropping one could widen what another row allows. A row
        left with every flag unset is dropped.

        Returns:
            The kept rows in their order, and one entry per row that lost a flag.
        """
        rows = list(rows)
        shortfalls = self._shortfalls(_granted_by_path(rows))
        kept: list[FileAccessRow] = []
        dropped: list[DroppedFileAccess] = []
        for path, item_type, *values in rows:
            not_held = shortfalls[path].flags if path in shortfalls else frozenset()
            lowered = [
                StorageAccess.UNSET
                if flag.field_name in not_held and value == StorageAccess.ALLOW
                else value
                for flag, value in zip(FILE_ACCESS_FLAGS, values, strict=True)
            ]
            dropped_flags = tuple(
                flag.field_name
                for flag, before, after in zip(FILE_ACCESS_FLAGS, values, lowered, strict=True)
                if before != after
            )
            if dropped_flags:
                dropped.append(DroppedFileAccess(path=path, flags=dropped_flags))
            if any(value != StorageAccess.UNSET for value in lowered):
                kept.append((path, item_type, *lowered))
        return kept, dropped

    def _shortfalls(self, granted_by_path: Mapping[str, _Granted]) -> dict[str, _Shortfall]:
        """Return what the saver lacks, by path, for the paths whose flags they cannot all hand out."""
        if not granted_by_path:
            return {}
        masks = self._resolver.file_masks_for_paths(granted_by_path)
        shortfalls = {}
        for path, granted in granted_by_path.items():
            shortfall = self._shortfall(path, granted, masks[path])
            if shortfall.flags:
                shortfalls[path] = shortfall
        return shortfalls

    def _shortfall(self, path: str, granted: _Granted, mask: int) -> _Shortfall:
        is_folder = granted.item_type == _FOLDER
        flags_not_held: set[str] = set()
        missing = 0
        lacking_inside = 0
        for flag in FILE_ACCESS_FLAGS:
            if flag.field_name not in granted.flags:
                continue
            needed = int(flag.permission) | (int(flag.permission_on_folder) if is_folder else 0)
            missing_here = needed & ~mask
            # Inside is asked only of a folder the saver holds the action on: one more
            # query would not change the refusal.
            if (
                not missing_here
                and is_folder
                and flag.field_name in _FLAGS_REACHING_INSIDE_A_FOLDER
            ):
                _, lacking = self._resolver.all_inside_have(path, flag.permission)
                # The same item may lack edit and delete: counted once.
                lacking_inside = max(lacking_inside, lacking)
                if lacking:
                    flags_not_held.add(flag.field_name)
            if missing_here:
                flags_not_held.add(flag.field_name)
                missing |= missing_here
        return _Shortfall(frozenset(flags_not_held), missing, lacking_inside)

    def _denial(self, shortfalls: Mapping[str, _Shortfall]) -> MachineFileAccessDeniedError:
        """The refusal naming each file the saver can view and counting the others."""
        kind = kind_for(_FILE_KIND_CODE)
        files = {
            file.path: file
            for file in self._resolver.with_actions(
                kind, kind.model._default_manager.filter(path__in=list(shortfalls))
            ).only("pk", "path", "item_type", kind.name_field)
        }
        denied: list[DeniedEntity] = []
        hidden_denied_count = 0
        viewing = int(Permission.READ)
        for path, shortfall in shortfalls.items():
            hidden_denied_count += shortfall.lacking_inside
            if not shortfall.missing:
                continue
            file = files.get(path)
            if file is None or getattr(file, _MASK_ANNOTATION) & viewing != viewing:
                hidden_denied_count += 1
                continue
            denied.extend(
                _denied_entities(
                    kind, file.pk, getattr(file, kind.name_field), shortfall.missing, item=file
                )
            )
        return MachineFileAccessDeniedError(denied=denied, hidden_denied_count=hidden_denied_count)


def _granted_by_path(rows: Iterable[FileAccessRow]) -> dict[str, _Granted]:
    """The flags any of the rows allows, by path."""
    granted: dict[str, tuple[str, set[str]]] = {}
    for path, item_type, *values in rows:
        flags = granted.setdefault(path, (item_type, set()))[1]
        flags.update(
            flag.field_name
            for flag, value in zip(FILE_ACCESS_FLAGS, values, strict=True)
            if value == StorageAccess.ALLOW
        )
    return {
        path: _Granted(item_type, frozenset(flags))
        for path, (item_type, flags) in granted.items()
        if flags
    }
