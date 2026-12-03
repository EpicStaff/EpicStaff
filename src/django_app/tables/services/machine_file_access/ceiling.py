from collections.abc import Hashable, Iterable, Mapping
from dataclasses import dataclass

from agents.models.surface_models import StorageAccess
from django.db.models import Model
from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import applicable_actions_for
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.errors import DeniedEntity, _denied_entities
from rbac.access.entity_permissions.kinds import (
    _MASK_ANNOTATION,
    FILE_ACCESS_FLAGS,
    _FileAccessFlag,
)
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE, kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.exceptions import OrgMembershipRequiredError
from rbac.models.enums import Permission
from tables.services.machine_file_access.compiler import FileAccessRow
from tables.services.machine_file_access.errors import MachineFileAccessDeniedError

_FOLDER = "folder"
_VIEW = int(Permission.READ)


@dataclass(frozen=True)
class DroppedFileAccess:
    """The allowed flags of one file access row a copy or a version restore did not carry over.

    Attributes:
        path: The file or folder of the row, as `StorageFile.path` holds it.
        flags: The dropped flags (`FILE_ACCESS_FLAGS` entries), in row order.
        source: The node or surface whose row it is, by name; "" when not told.
        file_gone: The flags were dropped because the file no longer exists (a flow
            version's row), not because the saver does not hold them; `path` is ""
            when the file is gone for good.
    """

    path: str
    flags: tuple[_FileAccessFlag, ...]
    source: str = ""
    file_gone: bool = False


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
        lacking_inside: Each item inside a folder that lacks one of those actions, with
            the actions it lacks.
    """

    flags: frozenset[str]
    missing: int
    missing_inside: int = 0
    lacking_inside: tuple[tuple[Model, int], ...] = ()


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
        refusal = self.refusal(before=before, after=after)
        if refusal is not None:
            raise refusal

    def refusal(
        self, *, before: Iterable[FileAccessRow], after: Iterable[FileAccessRow]
    ) -> MachineFileAccessDeniedError | None:
        """Return the refusal `assert_may_set` raises, or None when the saver may set `after`.

        For a caller that judges several machines before refusing any of them.
        """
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
        self, rows: Iterable[FileAccessRow], *, source: str = ""
    ) -> tuple[list[FileAccessRow], list[DroppedFileAccess]]:
        """Return the rows with every allowed flag the saver does not hold set to unset.

        For a copy, which keeps what the copier may hand out and reports the rest. Every
        row is kept, with its deny and unset flags as they are: they need nothing (spec
        8.2), and dropping a deny could widen what another row allows.

        Args:
            source: The node or surface the rows belong to, carried into each report.

        Returns:
            Every row in its order, lowered, and one entry per row that lost a flag.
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
                flag
                for flag, before, after in zip(FILE_ACCESS_FLAGS, values, lowered, strict=True)
                if before != after
            )
            if dropped_flags:
                dropped.append(DroppedFileAccess(path=path, flags=dropped_flags, source=source))
            kept.append((path, item_type, *lowered))
        return kept, dropped

    def _keys_refused[Key: Hashable](
        self, rows_by_key: Mapping[Key, Iterable[FileAccessRow]]
    ) -> set[Key]:
        """Return the keys whose rows allow a flag the saver may not hand out.

        As `assert_holds_all` judges each key's rows, but in the ceiling's queries once
        for every key, and without the refusal's wording: for a page telling which of its
        items are locked. Whether a flag is held on a path depends on that flag alone, so
        judging every key's flags together answers each key as judging it alone would.
        """
        granted_by_key = {key: _granted_by_path(rows) for key, rows in rows_by_key.items()}
        every_granted: dict[str, _Granted] = {}
        for granted_by_path in granted_by_key.values():
            for path, granted in granted_by_path.items():
                known = every_granted.get(path)
                every_granted[path] = (
                    granted
                    if known is None
                    else _Granted(granted.item_type, known.flags | granted.flags)
                )
        shortfalls = self._shortfalls(every_granted)
        return {
            key
            for key, granted_by_path in granted_by_key.items()
            if any(
                path in shortfalls and granted.flags & shortfalls[path].flags
                for path, granted in granted_by_path.items()
            )
        }

    def _shortfalls(self, granted_by_path: Mapping[str, _Granted]) -> dict[str, _Shortfall]:
        """Return what the saver lacks, by path, for the paths whose flags they cannot all hand out.

        Two queries at most: the saver's actions on the paths, then everything inside
        the folders whose flags the saver holds on the folder itself.
        """
        if not granted_by_path:
            return {}
        masks = self._resolver.file_masks_for_paths(granted_by_path)
        not_held_by_path: dict[str, set[str]] = {}
        missing_by_path: dict[str, int] = {}
        # Asked inside a folder only for flags the folder itself allows: what lies inside
        # would not change a refusal of the folder.
        held_on_folders: dict[str, list[_FileAccessFlag]] = {}
        for path, granted in granted_by_path.items():
            is_folder = granted.item_type == _FOLDER
            not_held, missing = set(), 0
            for flag in FILE_ACCESS_FLAGS:
                if flag.field_name not in granted.flags:
                    continue
                needed = int(flag.permission) | (int(flag.permission_on_folder) if is_folder else 0)
                if needed & ~masks[path]:
                    not_held.add(flag.field_name)
                    missing |= needed & ~masks[path]
                elif is_folder:
                    held_on_folders.setdefault(path, []).append(flag)
            not_held_by_path[path], missing_by_path[path] = not_held, missing

        shortfalls = {}
        items_inside = self._resolver._items_inside(held_on_folders)
        for path in granted_by_path:
            held = held_on_folders.get(path, [])
            needed_inside = 0
            for flag in held:
                needed_inside |= int(flag.permission)
            lacking_inside = tuple(
                (item, needed_inside & ~getattr(item, _MASK_ANNOTATION))
                for item in items_inside.get(path, ())
                if needed_inside & ~getattr(item, _MASK_ANNOTATION)
            )
            missing_inside = 0
            for _, lacking in lacking_inside:
                missing_inside |= lacking
            not_held = not_held_by_path[path] | {
                flag.field_name for flag in held if int(flag.permission) & missing_inside
            }
            if not_held:
                shortfalls[path] = _Shortfall(
                    frozenset(not_held), missing_by_path[path], missing_inside, lacking_inside
                )
        return shortfalls

    def _denial(self, shortfalls: Mapping[str, _Shortfall]) -> MachineFileAccessDeniedError:
        """The refusal naming each file the saver can view and counting the others, each once.

        An item inside a refused folder is named when the saver can view it and counted
        otherwise, like a file of the list itself; the folder is named with the action
        its contents lack.
        """
        kind = kind_for(_FILE_KIND_CODE)
        files = {
            file.path: file
            for file in self._resolver.with_actions(
                kind, kind.model._default_manager.filter(path__in=list(shortfalls))
            ).only("pk", kind.name_field, *kind._rule_item_fields)
        }
        denied: list[DeniedEntity] = []
        denied_inside: list[DeniedEntity] = []
        hidden_paths: set[str] = set()
        applicable = applicable_actions_for(kind.resource_type)

        def is_viewable(item: Model | None) -> bool:
            return item is not None and getattr(item, _MASK_ANNOTATION) & _VIEW == _VIEW

        def name_or_count(item: Model | None, path: str, missing: int) -> None:
            if not is_viewable(item):
                hidden_paths.add(path)
                return
            denied.extend(
                _denied_entities(kind, item.pk, getattr(item, kind.name_field), missing, item=item)
            )

        for path, shortfall in shortfalls.items():
            file = files.get(path)
            if shortfall.missing:
                name_or_count(file, path, shortfall.missing)
            for item, lacking in shortfall.lacking_inside:
                name_or_count(item, item.path, lacking)
            if is_viewable(file) and shortfall.missing_inside:
                denied_inside.extend(
                    DeniedEntity(
                        entity_type=kind.code,
                        id=file.pk,
                        name=getattr(file, kind.name_field),
                        action=action_code,
                    )
                    for action_code in bitmask_to_actions(
                        shortfall.missing_inside, applicable=applicable
                    )
                )
        return MachineFileAccessDeniedError(
            denied=list(dict.fromkeys(denied)),
            denied_inside=denied_inside,
            hidden_denied_count=len(hidden_paths),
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


def _ceiling_for_request(request) -> MachineFileAccessCeiling:
    """The ceiling of the caller of `request`; without a request nobody holds anything."""
    if request is None:
        return _ceiling_holding_nothing(org_id=None)
    return MachineFileAccessCeiling(EntityPermissionResolver.for_request(request))


def _ceiling_for_user(user, org_id: int) -> MachineFileAccessCeiling:
    """The ceiling of `user` in `org_id`; no user, or one outside the organization, holds nothing."""
    if user is None:
        return _ceiling_holding_nothing(org_id)
    try:
        return MachineFileAccessCeiling(EntityPermissionResolver.for_user(user, org_id))
    except OrgMembershipRequiredError:
        return _ceiling_holding_nothing(org_id)


def _ceiling_holding_nothing(org_id: int | None) -> MachineFileAccessCeiling:
    nobody = EffectivePermissions(is_superadmin=False, role=None, by_resource={})
    return MachineFileAccessCeiling(EntityPermissionResolver(nobody, org_id))
