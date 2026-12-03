from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from agents.models.surface_models import StorageAccess
from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import applicable_actions_for
from rbac.access.entity_permissions.errors import DeniedEntity, _denied_entities
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, FILE_ACCESS_FLAGS
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE, kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.errors import MachineFileAccessDeniedError

_FOLDER = "folder"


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
        missing_inside: The actions a folder's flags give that something inside it
            lacks, as a bit mask.
        lacking_inside: How many items inside a folder lack one of those actions.
    """

    flags: frozenset[str]
    missing: int
    missing_inside: int
    lacking_inside: int


class MachineFileAccessCeiling:
    """The delegation ceiling: a machine gets only the file actions its configurer holds (spec 8.2).

    List and view need View on the file or folder; edit needs Edit, and Create on a
    folder; delete needs Delete. A flag on a folder also needs its action on everything
    inside it, hidden items counted. Deny and unset need nothing.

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
        refusal = self._refusal(before=before, after=after)
        if refusal is not None:
            raise refusal

    def _refusal(
        self, *, before: Iterable[FileAccessRow], after: Iterable[FileAccessRow]
    ) -> MachineFileAccessDeniedError | None:
        """The refusal `assert_may_set` raises, or None when the saver may set `after`."""
        allowed_before = _granted_by_path(before)
        widened = {}
        for path, granted in _granted_by_path(after).items():
            already = allowed_before.get(path)
            new_flags = granted.flags - (already.flags if already is not None else frozenset())
            if new_flags:
                widened[path] = _Granted(granted.item_type, new_flags)
        shortfalls = self._shortfalls(widened)
        return self._denial(shortfalls) if shortfalls else None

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
        given = [flag for flag in FILE_ACCESS_FLAGS if flag.field_name in granted.flags]
        flags_not_held: set[str] = set()
        missing = 0
        for flag in given:
            needed = int(flag.permission) | (int(flag.permission_on_folder) if is_folder else 0)
            if needed & ~mask:
                flags_not_held.add(flag.field_name)
                missing |= needed & ~mask
        missing_inside = 0
        lacking_inside = 0
        if is_folder:
            # A folder's flag reaches everything inside it. Asked once per action, and only
            # for flags the folder itself allows: one more query would not change a refusal.
            held = [flag for flag in given if flag.field_name not in flags_not_held]
            for permission in dict.fromkeys(flag.permission for flag in held):
                _, lacking = self._resolver.all_inside_have(path, permission)
                if not lacking:
                    continue
                missing_inside |= int(permission)
                # The same item may lack several actions: counted once.
                lacking_inside = max(lacking_inside, lacking)
                flags_not_held.update(
                    flag.field_name for flag in held if flag.permission == permission
                )
        return _Shortfall(frozenset(flags_not_held), missing, missing_inside, lacking_inside)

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
        denied_inside: list[DeniedEntity] = []
        hidden_denied_count = 0
        viewing = int(Permission.READ)
        applicable = applicable_actions_for(kind.resource_type)
        for path, shortfall in shortfalls.items():
            # What lacks an action inside a folder is never named, whether hidden or not.
            hidden_denied_count += shortfall.lacking_inside
            file = files.get(path)
            if file is None or getattr(file, _MASK_ANNOTATION) & viewing != viewing:
                hidden_denied_count += 1 if shortfall.missing else 0
                continue
            name = getattr(file, kind.name_field)
            if shortfall.missing:
                denied.extend(_denied_entities(kind, file.pk, name, shortfall.missing, item=file))
            denied_inside.extend(
                DeniedEntity(entity_type=kind.code, id=file.pk, name=name, action=action_code)
                for action_code in bitmask_to_actions(
                    shortfall.missing_inside, applicable=applicable
                )
            )
        return MachineFileAccessDeniedError(
            denied=denied, denied_inside=denied_inside, hidden_denied_count=hidden_denied_count
        )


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
