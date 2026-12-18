from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial, reduce
from operator import or_

from agents.models.surface_models import StorageAccess
from django.db.models import QuerySet
from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import applicable_actions_for
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.errors import DeniedEntity
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS, _FileAccessFlag
from rbac.access.entity_permissions.registry import _FILE_KIND_CODE, kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.exceptions import OrgMembershipRequiredError
from rbac.models.enums import Permission
from tables.services.machine_file_access.compiler import FileAccessRow, _entry_path
from tables.services.machine_file_access.errors import (
    FlowFilePickDeniedError,
    FlowFilesChangeDeniedError,
    MachineFileAccessDeniedError,
    NodeLockedError,
    NodeSurfacesDeniedError,
    RefusedFileAction,
    RefusedFileActionOpening,
    RefusedFlowFilePick,
)
from tables.services.machine_file_access.rows import surfaces_shown_to

_FOLDER = "folder"


@dataclass(frozen=True)
class DroppedFileAccess:
    """The allowed flags of one file access row a copy or a version restore did not carry over.

    Attributes:
        path: The file or folder of the row, as `StorageFile.path` holds it.
        flags: The dropped flags (`FILE_ACCESS_FLAGS` entries), in row order.
        source: The node or surface whose row it is, by name; `FLOW_FILES_WARNING_SOURCE`
            for a row of the flow's Flow files; "" when not told.
        file_gone: The flags were dropped because the file no longer exists (a flow
            version's row), not because the saver does not hold them.
        hidden: It stands for every row of `source` that lost flags whose file the reader
            cannot view, or that is gone for good (with `file_gone`): `path` is "" and
            `flags` empty, so the warning names and counts none of them.
        of_flow_files: The row is one of the flow's Flow files (`for_flow_files`).
    """

    path: str
    flags: tuple[_FileAccessFlag, ...]
    source: str = ""
    file_gone: bool = False
    hidden: bool = False
    of_flow_files: bool = False

    @classmethod
    def for_flow_files(cls, **fields) -> "DroppedFileAccess":
        """What a row of the flow's Flow files lost."""
        return cls(source=FLOW_FILES_WARNING_SOURCE, of_flow_files=True, **fields)


# The `source` of what a row of a flow's Flow files lost; a node's row names its node.
FLOW_FILES_WARNING_SOURCE = "flow files"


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
        needed_inside: What a folder's flags need of (every file, every folder) inside
            it, as bit masks.
    """

    flags: frozenset[str]
    missing: int
    missing_inside: int = 0
    needed_inside: tuple[int, int] = (0, 0)


# Builds the refusal of rows a saver may not hand out, from the ceiling's refusal and, by
# path, what the rows allow and what the saver lacks on each path they can view.
# Reads the rows a refusal may tell of (`MachineFileAccessCeiling.assert_may_change_node`).
_ToldRows = Callable[[], Iterable[FileAccessRow]]

_RefusalBuilder = Callable[
    [MachineFileAccessDeniedError, Mapping[str, tuple[_Granted, _Shortfall]]],
    MachineFileAccessDeniedError,
]


class MachineFileAccessCeiling:
    """The delegation ceiling: a machine gets only the file actions its configurer holds (spec 8.2).

    List and view need View on the file or folder; edit needs Edit, and Create on a
    folder; delete needs Delete. A flag on a folder also needs its action on everything
    inside it, hidden items counted, and on each folder inside what it needs on the
    folder itself. Deny and unset need nothing.

    A row is a `FileAccessRow`. Rows of one path are read together: a flag counts as
    given when any of them allows it, whatever another one denies, so rows combined from
    several lists are never under-checked.
    """

    def __init__(self, resolver: EntityPermissionResolver):
        self._resolver = resolver

    def refusal(
        self, *, before: Iterable[FileAccessRow], after: Iterable[FileAccessRow]
    ) -> MachineFileAccessDeniedError | None:
        """Return the refusal of `after`, or None when the saver holds every flag it allows that `before` did not.

        Only what becomes reachable is checked (`_newly_granted`): a flag already
        allowed before keeps saving even if the saver lost the action since, and taking a
        deny row away counts as allowing what it denied. The refusal names every such
        file the saver can view and tells the others only as existing.
        """
        return self._refusal_of_each([(before, after)])

    def _refusal_of_each(
        self,
        changes: Iterable[tuple[Iterable[FileAccessRow], Iterable[FileAccessRow]]],
        *,
        meets_unseen_allows: bool = False,
    ) -> MachineFileAccessDeniedError | None:
        """Return one refusal for several machines' changes, each a (before, after) pair, or None.

        Each machine is judged on its own rows (a deny of one never hides what another
        allows); what every machine newly gives is checked in one set of queries, so the
        refusal tells each item once.

        Args:
            meets_unseen_allows: The rows are one list among others its machines combine
                (a shared surface): see `_newly_granted`.
        """
        granted: dict[str, _Granted] = {}
        for before, after in changes:
            _merge_into(
                granted,
                _newly_granted(list(before), list(after), meets_unseen_allows=meets_unseen_allows),
            )
        shortfalls = self._shortfalls(granted)
        return self._denial(shortfalls) if shortfalls else None

    def _assert_may_change(
        self,
        *,
        before: Sequence[FileAccessRow],
        after: Sequence[FileAccessRow],
        code_runs_anew: bool,
        lists: Iterable[tuple[Sequence[FileAccessRow], Sequence[FileAccessRow]]] = (),
    ) -> None:
        """Raise the `refusal` of a machine's change as `_judged_change` judges it, and of each list it changes.

        Args:
            before: Every row the machine combines now.
            after: Every row it combines after the change.
            lists: Each list of the machine the change saves or newly attaches, as (its
                rows before, its rows after). Each is also judged on its own: a row new or
                wider in it needs the saver's actions even where another list of the
                machine already allows them, since the row outlives that other list.

        Raises:
            MachineFileAccessDeniedError: A newly allowed flag needs an action the saver
                lacks, told as `refusal` tells it; all or nothing.
        """
        refusal = self._refusal_of_each(
            [_judged_change(before, after, code_runs_anew=code_runs_anew), *lists]
        )
        if refusal is not None:
            raise refusal

    def assert_may_change_flow_files(
        self, before: list[FileAccessRow], after: list[FileAccessRow]
    ) -> None:
        """Require the saver to hold every action of a flow's Flow files that `after` changes.

        Who ticked an action does not matter: ticking it and unticking it both need what
        giving it to a machine needs (the class docstring), and a row that is gone needs
        it for each action it had ticked. An action left as it was needs nothing.

        Args:
            before: The flow's rows now, a file or folder once.
            after: Its rows after the save, a file or folder once.

        Raises:
            FlowFilesChangeDeniedError: The saver lacks what a changed action needs. The
                body is every ceiling refusal's; the message names only rows the saver
                can view.
        """
        changes = _flow_file_changes(before, after)
        shortfalls = self._shortfalls(
            {
                path: _Granted(item_type, frozenset(changed))
                for path, (item_type, changed) in changes.items()
            }
        )
        if not shortfalls:
            return
        viewable = self._viewable_paths(shortfalls)
        raise FlowFilesChangeDeniedError(
            refusal=self._denial(shortfalls),
            refused_actions=[
                refused
                for path, shortfall in shortfalls.items()
                if path in viewable
                for refused in _refused_file_actions(path, *changes[path], shortfall)
            ],
        )

    def assert_may_pick(self, rows: list[FileAccessRow]) -> None:
        """Require the saver to hold every action the rows allow: a node newly picks them.

        Picking is a grant: each allowed action needs what ticking it in the flow's Flow
        files needs (the class docstring). The rows are as the node gets them
        (`NodeFileAccessSlot.access_row`): of a File Extractor or Audio node, View alone.

        Raises:
            FlowFilePickDeniedError: The saver lacks what an allowed action needs. The
                body is every ceiling refusal's; the message names only rows the saver
                can view.
        """
        self._assert_holds_every_allowed(rows, _refused_picks)

    def assert_may_give_through_surfaces(
        self, rows: list[FileAccessRow], *, told_rows: _ToldRows | None = None
    ) -> None:
        """Require the saver to hold every action an agent or task node gets in its flow.

        The rows are the node's whole access after the save (`effective_rows`), judged as
        one whole: an action the node already had needs the saver as much as a new one.
        Each allowed action needs what giving it to any machine needs (the class
        docstring); a denied one needs nothing.

        Args:
            told_rows: Reads what the saver may be told the node gets, when that is less
                than `rows` (surfaces they are not shown), as `assert_may_change_node`
                takes it.

        Raises:
            NodeSurfacesDeniedError: The saver lacks what an allowed action needs. The
                body is every ceiling refusal's; the message names only files the saver
                can view.
        """
        self._assert_holds_every_allowed(
            rows,
            partial(
                _refused_actions_error,
                NodeSurfacesDeniedError,
                RefusedFileActionOpening.GIVEN_THROUGH_SURFACES,
            ),
            told_rows=told_rows,
        )

    def assert_may_change_node(
        self, rows: list[FileAccessRow], *, told_rows: _ToldRows | None = None
    ) -> None:
        """Require the saver to hold every action a node has: else the node is locked for them.

        The rows are every action the node has now (`NodeFileAccessLock`), judged as one
        whole, each allowed action as giving it to a machine is judged (the class
        docstring).

        Args:
            told_rows: Reads what the saver may be told the node has, when that is less
                than `rows` (an agent or task node's surfaces they are not shown), each a
                part of what `rows` give (`reached_in`); read only once the saver is
                refused. None: all of `rows`. Only refused actions these rows give are
                told; the others only as existing (`has_hidden_denied_entities`).

        Raises:
            NodeLockedError: The saver lacks what an allowed action needs. The body is
                every ceiling refusal's; the message names only files the saver can view.
        """
        self._assert_holds_every_allowed(
            rows,
            partial(
                _refused_actions_error,
                NodeLockedError,
                RefusedFileActionOpening.HAD_BY_THE_LOCKED_NODE,
            ),
            told_rows=told_rows,
        )

    def shown_surfaces(self) -> QuerySet | None:
        """The shared surfaces whose content the saver is shown (`surfaces_shown_to`)."""
        return surfaces_shown_to(self._resolver)

    def _assert_holds_every_allowed(
        self,
        rows: Iterable[FileAccessRow],
        refused: _RefusalBuilder,
        *,
        told_rows: _ToldRows | None = None,
    ) -> None:
        """Raise what `refused` builds when the saver lacks what an action the rows allow needs.

        `refused` gets the ceiling's refusal and, by path, what the rows allow there and
        what the saver lacks, for each path the saver can view.

        Args:
            told_rows: Reads the rows the refusal may tell of, each a part of what `rows`
                give (`reached_in`), once the saver is refused; None: all of `rows`. An action they allow is told when
                the saver lacks what it needs. A refused action of `rows` that no told
                refused action reaches (on its path or on a folder around it) is told
                only as existing.
        """
        granted = _granted_by_path(rows)
        shortfalls = self._shortfalls(granted)
        if not shortfalls:
            return
        untold = False
        if told_rows is not None:
            refused_by_flag = _paths_by_flag_of(granted, shortfalls)
            granted = _granted_by_path(told_rows())
            shortfalls = self._shortfalls(granted)
            told_by_flag = _paths_by_flag_of(granted, shortfalls)
            untold = any(
                not _covered(path, told_by_flag.get(flag, set()))
                for flag, paths in refused_by_flag.items()
                for path in paths
            )
        refusal = (
            self._denial(shortfalls)
            if shortfalls
            else MachineFileAccessDeniedError(denied=[], has_hidden_denied_entities=True)
        )
        if untold and not refusal.given_has_hidden_denied_entities:
            refusal = MachineFileAccessDeniedError(
                denied=refusal.denied,
                denied_inside=refusal.denied_inside,
                has_hidden_denied_entities=True,
                more_denied_count=refusal.given_more_denied_count,
            )
        viewable = self._viewable_paths(shortfalls) if shortfalls else set()
        raise refused(
            refusal,
            {
                path: (granted[path], shortfall)
                for path, shortfall in shortfalls.items()
                if path in viewable
            },
        )

    def _viewable_paths(self, paths: Iterable[str]) -> set[str]:
        """The paths among these the saver can view: the message of a refusal names no other."""
        masks = self._resolver.file_masks_for_paths(paths)
        return {path for path, mask in masks.items() if mask & Permission.READ}

    def viewable_files(self, file_ids: Iterable[int]) -> dict[int, tuple[str, str]]:
        """Return the (path, item type) of each of these stored files and folders the saver can view, by id.

        A file of another organization or in the recycle bin is left out like one that
        does not exist. One query; no ids, no query.
        """
        file_ids = set(file_ids)
        if not file_ids:
            return {}
        kind = kind_for(_FILE_KIND_CODE)
        viewable = self._resolver.accessible(
            kind, Permission.READ, kind.model._default_manager.filter(pk__in=file_ids)
        )
        return {
            file_id: (path, item_type)
            for file_id, path, item_type in viewable.values_list("pk", "path", "item_type")
        }

    def _held_subsets(
        self,
        groups: Sequence[tuple[str, list[FileAccessRow]]],
        *,
        judged: dict[tuple[str, str], bool] | None = None,
    ) -> tuple[list[list[FileAccessRow]], list[DroppedFileAccess]]:
        """Return each machine's rows with every allowed flag the saver does not hold set to unset.

        For a copy, which keeps what the copier may hand out and reports the rest. Every
        row is kept, with its deny and unset flags as they are: they need nothing (spec
        8.2), and dropping a deny could widen what another row allows.

        Several machines at once, each a (source, rows) pair, in one set of queries:
        whether a flag is held on a path depends on that flag alone, so judging every
        group's rows together lowers each group as judging it alone would.

        Args:
            groups: Each machine's rows, with the node or surface they belong to by name,
                carried into each report.
            judged: Whether the saver holds each (path, flag name) judged before, filled
                in with what this call judges: a caller lowering rows in several calls
                (a copy, node by node) runs the ceiling's queries only for what is new.

        Returns:
            Each group's rows, lowered, in group and row order, and one report per row
            that lost a flag.
        """
        judged = {} if judged is None else judged
        self._judge(_granted_by_path(row for _, rows in groups for row in rows), judged)
        kept_by_group: list[list[FileAccessRow]] = []
        dropped: list[DroppedFileAccess] = []
        for source, rows in groups:
            kept: list[FileAccessRow] = []
            for path, item_type, *values in rows:
                not_held = {
                    flag.field_name
                    for flag in FILE_ACCESS_FLAGS
                    if not judged.get((path, flag.field_name), True)
                }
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
            kept_by_group.append(kept)
        return kept_by_group, dropped

    def _judge(
        self, granted_by_path: Mapping[str, _Granted], judged: dict[tuple[str, str], bool]
    ) -> None:
        """Record in `judged` whether the saver holds each allowed flag not judged yet, by (path, flag name)."""
        unjudged = {}
        for path, granted in granted_by_path.items():
            flags = frozenset(name for name in granted.flags if (path, name) not in judged)
            if flags:
                unjudged[path] = _Granted(granted.item_type, flags)
        shortfalls = self._shortfalls(unjudged)
        for path, granted in unjudged.items():
            not_held = shortfalls[path].flags if path in shortfalls else frozenset()
            judged.update(((path, name), name not in not_held) for name in granted.flags)

    def flags_held_on(self, item_types: Mapping[str, str]) -> dict[str, frozenset[str]]:
        """Return the flags the saver may give a machine on each file or folder, by path.

        Each flag is judged as giving it is (the class docstring): on a folder, on the folder
        and everything inside it. In the ceiling's queries once for every path: for a page
        telling which cells of its rows its reader may tick, untick or pick.

        Args:
            item_types: The item type of each path, as `StorageFile` stores them.

        Returns:
            The names (`field_name`) of the flags held, by path.
        """
        every_flag = frozenset(flag.field_name for flag in FILE_ACCESS_FLAGS)
        judged: dict[tuple[str, str], bool] = {}
        self._judge(
            {path: _Granted(item_type, every_flag) for path, item_type in item_types.items()},
            judged,
        )
        return {
            path: frozenset(name for name in every_flag if judged[path, name])
            for path in item_types
        }

    def keys_refused[Key: Hashable](
        self, rows_by_key: Mapping[Key, Iterable[FileAccessRow]]
    ) -> set[Key]:
        """Return the keys whose rows allow a flag the saver may not hand out.

        As `refusal` judges each key's rows without a before, but in the ceiling's queries once
        for every key, and without the refusal's wording: for a page telling which of its
        items are locked. Whether a flag is held on a path depends on that flag alone, so
        judging every key's flags together answers each key as judging it alone would.

        The node lock (`NodeFileAccessLock.is_locked`) answers with it: a key it leaves
        out is a node the saver may change.
        """
        granted_by_key = {key: _newly_granted([], list(rows)) for key, rows in rows_by_key.items()}
        every_granted: dict[str, _Granted] = {}
        for granted_by_path in granted_by_key.values():
            _merge_into(every_granted, granted_by_path)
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

        Two queries at most: the saver's actions on the paths, then which actions
        something inside the folders whose flags the saver holds on the folder itself
        lacks; no item inside is read.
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
                needed = _needed_on_a_folder(flag) if is_folder else int(flag.permission)
                if needed & ~masks[path]:
                    not_held.add(flag.field_name)
                    missing |= needed & ~masks[path]
                elif is_folder:
                    held_on_folders.setdefault(path, []).append(flag)
            not_held_by_path[path], missing_by_path[path] = not_held, missing

        # A file inside needs each flag's action; a folder inside its folder action too, as
        # the folder itself does: edit lets the machine create files in every folder inside.
        needed_inside_by_folder = {
            path: (
                reduce(or_, (int(flag.permission) for flag in held)),
                reduce(or_, (_needed_on_a_folder(flag) for flag in held)),
            )
            for path, held in held_on_folders.items()
        }
        shortfalls = {}
        missing_inside_by_folder = self._resolver.file_actions_lacking_inside(
            needed_inside_by_folder
        )
        for path in granted_by_path:
            held = held_on_folders.get(path, [])
            missing_inside = missing_inside_by_folder.get(path, 0)
            not_held = not_held_by_path[path] | {
                flag.field_name for flag in held if _needed_on_a_folder(flag) & missing_inside
            }
            if not_held:
                shortfalls[path] = _Shortfall(
                    frozenset(not_held),
                    missing_by_path[path],
                    missing_inside,
                    needed_inside_by_folder.get(path, (0, 0)),
                )
        return shortfalls

    def _denial(self, shortfalls: Mapping[str, _Shortfall]) -> MachineFileAccessDeniedError:
        """The refusal naming each file the saver can view, each once, and saying only that others exist.

        An item inside a refused folder is named when the saver can view it and told as
        hidden otherwise, like a file of the list itself, up to `NAMED_DENIED_LIMIT` named;
        the folder is named with the action its contents lack.
        """
        folders_inside = self._folders_lacking_inside(shortfalls)
        # A folder named for its contents may be refused by `refused_files` as well (it
        # lacks an action itself, or a folder around it needs one of it). It is then told
        # once: the error's named limit counts it if it is left out.
        refused = self._resolver.refused_files(
            missing_at={
                path: shortfall.missing
                for path, shortfall in shortfalls.items()
                if shortfall.missing
            },
            needed_inside={
                path: shortfall.needed_inside
                for path, shortfall in shortfalls.items()
                if shortfall.missing_inside
            },
            named_elsewhere={folder.id for folder in folders_inside},
        )
        return MachineFileAccessDeniedError(
            denied=refused.denied,
            denied_inside=folders_inside,
            has_hidden_denied_entities=refused.has_hidden_denied_entities,
            more_denied_count=refused.more_denied_count,
        )

    def _folders_lacking_inside(self, shortfalls: Mapping[str, _Shortfall]) -> list[DeniedEntity]:
        """Name each refused folder the saver can view with the actions its contents lack."""
        paths = [path for path, shortfall in shortfalls.items() if shortfall.missing_inside]
        if not paths:
            return []
        kind = kind_for(_FILE_KIND_CODE)
        viewable = {
            folder.path: folder
            for folder in self._resolver.accessible(
                kind, Permission.READ, kind.model._default_manager.filter(path__in=paths)
            ).only("pk", "path", kind.name_field)
        }
        applicable = applicable_actions_for(kind.resource_type)
        return [
            DeniedEntity(
                entity_type=kind.code,
                id=viewable[path].pk,
                name=getattr(viewable[path], kind.name_field),
                action=action_code,
            )
            for path in paths
            if path in viewable
            for action_code in bitmask_to_actions(
                shortfalls[path].missing_inside, applicable=applicable
            )
        ]


def _needed_on_a_folder(flag: _FileAccessFlag) -> int:
    """The actions a flag needs on a folder, as a bit mask: its action, and its folder action."""
    return int(flag.permission) | int(flag.permission_on_folder)


def _flow_file_changes(
    before: Sequence[FileAccessRow], after: Sequence[FileAccessRow]
) -> dict[str, tuple[str, dict[str, RefusedFileActionOpening]]]:
    """The actions that differ between two states of a flow's Flow files.

    Returns:
        By path, in path order: the item type, and the change of each differing flag by
        flag name. A row that is gone changes each flag it allowed; one without an
        allowed flag changes nothing by coming or going.
    """
    allowed_before = _granted_by_path(before)
    allowed_after = _granted_by_path(after)
    paths_after = {path for path, *_ in after}
    changes = {}
    for path in sorted(allowed_before.keys() | allowed_after.keys()):
        was, now = allowed_before.get(path), allowed_after.get(path)
        flags_before = was.flags if was else frozenset()
        flags_after = now.flags if now else frozenset()
        taken = (
            RefusedFileActionOpening.UNTICKED
            if path in paths_after
            else RefusedFileActionOpening.ROW_REMOVED
        )
        changed = {
            **dict.fromkeys(flags_after - flags_before, RefusedFileActionOpening.TICKED),
            **dict.fromkeys(flags_before - flags_after, taken),
        }
        if changed:
            changes[path] = ((was or now).item_type, changed)
    return changes


def _refused_file_actions(
    path: str,
    item_type: str,
    openings: Mapping[str, RefusedFileActionOpening],
    shortfall: _Shortfall,
) -> list[RefusedFileAction]:
    """The actions on one file or folder the saver is refused, each with what they lack for it.

    Args:
        openings: How the sentence of each action opens, by flag name.
    """
    refused_actions = []
    for flag in FILE_ACCESS_FLAGS:
        if flag.field_name not in shortfall.flags:
            continue
        needed = _needed_on_a_folder(flag) if item_type == _FOLDER else int(flag.permission)
        # A flag lacking on the folder itself is not asked about inside it (`_shortfalls`).
        missing = needed & shortfall.missing
        refused_actions.append(
            RefusedFileAction(
                path=path,
                item_type=item_type,
                action_name=flag.action_name,
                opening=openings[flag.field_name],
                missing=missing or _needed_on_a_folder(flag) & shortfall.missing_inside,
                missing_inside=not missing,
            )
        )
    return refused_actions


def _refused_actions_error(
    error_class: type[NodeSurfacesDeniedError] | type[NodeLockedError],
    opening: RefusedFileActionOpening,
    refusal: MachineFileAccessDeniedError,
    viewable: Mapping[str, tuple[_Granted, _Shortfall]],
) -> MachineFileAccessDeniedError:
    """A `_RefusalBuilder` telling each refused action with one opening."""
    return error_class(
        refusal=refusal,
        refused_actions=[
            refused
            for path, (granted, shortfall) in viewable.items()
            for refused in _refused_file_actions(
                path, granted.item_type, dict.fromkeys(granted.flags, opening), shortfall
            )
        ],
    )


def _refused_picks(
    refusal: MachineFileAccessDeniedError, viewable: Mapping[str, tuple[_Granted, _Shortfall]]
) -> FlowFilePickDeniedError:
    """A `_RefusalBuilder` telling each refused pick with the actions the saver lacks of its row."""
    return FlowFilePickDeniedError(
        refusal=refusal,
        picks=[
            RefusedFlowFilePick(
                path=path,
                item_type=granted.item_type,
                action_names=tuple(
                    flag.action_name
                    for flag in FILE_ACCESS_FLAGS
                    if flag.field_name in shortfall.flags
                ),
            )
            for path, (granted, shortfall) in viewable.items()
        ],
    )


def _judged_change(
    before: Sequence[FileAccessRow], after: Sequence[FileAccessRow], *, code_runs_anew: bool
) -> tuple[Sequence[FileAccessRow], Sequence[FileAccessRow]]:
    """A machine's change as the ceiling judges it: no before when code newly runs with its rows.

    Code runs anew with the rows when it changes under them, and when a tool using
    storage is newly allowed on the machine: either may read every row, so every allowed
    flag of `after` needs the saver's action (spec 8.2).
    """
    return ((), after) if code_runs_anew else (before, after)


def _newly_granted(
    before: Sequence[FileAccessRow],
    after: Sequence[FileAccessRow],
    *,
    meets_unseen_allows: bool = False,
) -> dict[str, _Granted]:
    """The flags `after` makes reachable that `before` did not, by the path to check them on.

    The one owner of "what does this change give a machine". Rows are read as a
    credential reads them: a folder row covers its contents, and a deny wins over an
    allow. So per flag:

    - an allow on a path no allow of `before` covered is new on that path;
    - an allow on a path a deny of `before` covered is new there, unless a deny of
      `after` still covers it;
    - otherwise each deny of `before` inside the allowed path that `after` no longer
      covers with a deny frees that inner path: new there (spec 8.2, taking a deny
      away counts as allowing what it denied).

    Denies of `after` are read only against `before`'s denies, never to hide an allow of
    `after`: rows merged from several machines (a python tool's) are never under-checked.
    With no `before`, every allowed flag is new.

    With `meets_unseen_allows` (a shared surface, whose machines combine it with lists
    this change does not see), every deny of `before` that no deny of `after` still
    covers is new on its path, whether or not these rows allow around it: the allow it
    held back may come from another list. Fails closed.

    Paths are compared as the credential writes them (`_entry_path`); the result is
    keyed by the rows' own paths.
    """
    # NOTE: pairwise scan of paths per flag, fine for lists of tens of rows; index by
    # prefix if lists grow to thousands.
    stored_paths = {
        _entry_path(path, item_type): (path, item_type) for path, item_type, *_ in (*before, *after)
    }
    before_allowed, before_denied = _paths_by_flag(before)
    after_allowed, after_denied = _paths_by_flag(after)
    new_flags: dict[str, set[str]] = {}
    for flag in FILE_ACCESS_FLAGS:
        name = flag.field_name
        denied_before = before_denied.get(name, set())
        denied_after = after_denied.get(name, set())
        for path in after_allowed.get(name, set()):
            if not _covered(path, before_allowed.get(name, set())):
                new_flags.setdefault(path, set()).add(name)
            elif _covered(path, denied_before):
                if not _covered(path, denied_after):
                    new_flags.setdefault(path, set()).add(name)
            else:
                for freed in denied_before:
                    if (
                        freed != path
                        and _covered(freed, {path})
                        and not _covered(freed, denied_after)
                    ):
                        new_flags.setdefault(freed, set()).add(name)
        if meets_unseen_allows:
            for freed in denied_before:
                if not _covered(freed, denied_after):
                    new_flags.setdefault(freed, set()).add(name)
    return {
        stored_paths[path][0]: _Granted(stored_paths[path][1], frozenset(flags))
        for path, flags in new_flags.items()
    }


def _paths_by_flag(
    rows: Iterable[FileAccessRow],
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """The paths each flag is allowed on, and those it is denied on, by flag name, as `_entry_path` writes them."""
    allowed: dict[str, set[str]] = {}
    denied: dict[str, set[str]] = {}
    for stored_path, item_type, *values in rows:
        path = _entry_path(stored_path, item_type)
        for flag, value in zip(FILE_ACCESS_FLAGS, values, strict=True):
            if value == StorageAccess.ALLOW:
                allowed.setdefault(flag.field_name, set()).add(path)
            elif value == StorageAccess.DENY:
                denied.setdefault(flag.field_name, set()).add(path)
    return allowed, denied


def reached_in(
    told_rows: Iterable[FileAccessRow], rows: Sequence[FileAccessRow]
) -> list[FileAccessRow]:
    """`told_rows` with each allowed flag left unset where `rows` do not reach it.

    A flag is reached on a path when a row of `rows` on it or around it allows it and none
    denies it, as a credential reads them. For the rows a refusal tells of
    (`assert_may_change_node`): what they allow but the machine's whole rows take away is
    not the machine's, and is never told.
    """
    allowed, denied = _paths_by_flag(rows)
    reached = []
    for path, item_type, *values in told_rows:
        entry_path = _entry_path(path, item_type)
        reached.append(
            (
                path,
                item_type,
                *(
                    value
                    if value != StorageAccess.ALLOW
                    or (
                        _covered(entry_path, allowed.get(flag.field_name, set()))
                        and not _covered(entry_path, denied.get(flag.field_name, set()))
                    )
                    else StorageAccess.UNSET
                    for flag, value in zip(FILE_ACCESS_FLAGS, values, strict=True)
                ),
            )
        )
    return reached


def _paths_by_flag_of(
    granted: Mapping[str, _Granted], shortfalls: Mapping[str, _Shortfall]
) -> dict[str, set[str]]:
    """The paths each refused flag is refused on, by flag name, as `_entry_path` writes them."""
    paths: dict[str, set[str]] = {}
    for path, shortfall in shortfalls.items():
        for flag_name in shortfall.flags:
            paths.setdefault(flag_name, set()).add(_entry_path(path, granted[path].item_type))
    return paths


def _covered(path: str, by: Iterable[str]) -> bool:
    """Whether a row on one of the paths `by` reaches `path`: the same path, or a folder holding it."""
    return any(path == other or (other.endswith("/") and path.startswith(other)) for other in by)


def _merge_into(granted: dict[str, _Granted], more: Mapping[str, _Granted]) -> None:
    for path, extra in more.items():
        known = granted.get(path)
        granted[path] = (
            extra if known is None else _Granted(extra.item_type, known.flags | extra.flags)
        )


def _render_file_access_warning(dropped: DroppedFileAccess) -> dict:
    """The `warnings` item telling a dropped file action, for a copy's or a flow version's response."""
    actions = [flag.action_name for flag in dropped.flags]
    listed = ", ".join(actions)
    place = "the flow files" if dropped.of_flow_files else f"'{dropped.source}'"
    if dropped.hidden and dropped.file_gone:
        message = f"Dropped actions on some files that no longer exist in {place}"
    elif dropped.hidden:
        message = f"Dropped actions on some files you don't have access to in {place}"
    elif dropped.file_gone:
        message = f"Dropped {listed} on '{dropped.path}' in {place} — the file no longer exists"
    else:
        held_word = "it" if len(actions) == 1 else "them"
        message = f"Dropped {listed} on '{dropped.path}' in {place} — you do not hold {held_word}"
    return {
        "type": "file_access_dropped",
        "path": dropped.path,
        "source": dropped.source,
        "actions": actions,
        "message": message,
    }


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
    return MachineFileAccessCeiling(_resolver_for_user(user, org_id))


def _ceiling_holding_nothing(org_id: int | None) -> MachineFileAccessCeiling:
    return MachineFileAccessCeiling(_resolver_holding_nothing(org_id))


def _ceiling_holding_everything(org_id: int) -> MachineFileAccessCeiling:
    """The ceiling of an internal write, which has no acting user to be short of an action."""
    everything = EffectivePermissions(is_superadmin=True, role=None, by_resource={})
    return MachineFileAccessCeiling(EntityPermissionResolver(everything, org_id))


def _resolver_for_user(user, org_id: int) -> EntityPermissionResolver:
    """The actions of `user` in `org_id`; no user, or one outside the organization, holds nothing."""
    if user is None:
        return _resolver_holding_nothing(org_id)
    try:
        return EntityPermissionResolver.for_user(user, org_id)
    except OrgMembershipRequiredError:
        return _resolver_holding_nothing(org_id)


def _resolver_holding_nothing(org_id: int | None) -> EntityPermissionResolver:
    nobody = EffectivePermissions(is_superadmin=False, role=None, by_resource={})
    return EntityPermissionResolver(nobody, org_id)
