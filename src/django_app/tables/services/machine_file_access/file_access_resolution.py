"""Resolution of machine file access: rows in, per item and action, and the entries a credential grants.

Only an allowed action gives anything; "unset" and "deny" both leave an action closed.

- One list (a surface, a flow's Flow files): an item's own row decides; with no own row,
  the nearest folder row above it; with none, nothing (`resolve_list`). A closer allow
  beats a farther deny.
- Several surfaces of one agent: each resolved alone, then per item and action any deny
  closes, else any allow gives, else nothing (`merge_surfaces`). Deny only matters here.
- An agent in a flow: an action is allowed only where its surfaces and the flow's Flow
  files both allow it (`intersect`).
- A code node: the flow's result, kept only at or under the rows it picks; a view-only
  slot keeps View only (`narrow_to_picks`). A pick never opens what the flow closes.
- A change: what a result after it allows that the result before did not
  (`newly_allowed`), and what one surface's result before denies that its result after
  no longer does (`given_up_denies`): the parts of a change the delegation ceiling judges.

A resolved result keeps each value as allow, deny or unset, and whether it came from the
item's own row, so editors can tell "closed by its own row" from "no row". Rows of binned
files are not inputs: callers pass live rows only.

`to_entries` turns a result into the entries of a storage credential. An entry allows
what is allowed on its path and not already given by an allowed entry above; it denies
what is closed on its path while an allowed entry above would reach it. A Deny above
beats an Allow below, so a file allowed inside a closed folder inside an open folder
stays closed. List on a file gives nothing. `enforced` reads a result as such a
credential gives it, and `storage_limits` tells where the two differ, with a listing
that shows the names inside a folder closed for List.

Editors compare a result over every row with one over the rows a reader can view
(`differs_at_or_inside`) to tell that access they cannot see changes what they are shown.
"""

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from agents.models.surface_models import StorageAccess
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from tables.services.machine_file_access.file_access_entries import (
    CompiledFileAccess,
    FileAccessRow,
    entry_path,
)

RowValue = Literal["allow", "deny", "unset"]

_ACTIONS: tuple[StorageAction, ...] = tuple(flag.storage_action for flag in FILE_ACCESS_FLAGS)
# List reaches only folders: on a file it gives nothing and closes nothing.
_FILE_ACTIONS = tuple(action for action in _ACTIONS if action != StorageAction.LIST)
_NOTHING: Mapping[StorageAction, RowValue] = dict.fromkeys(_ACTIONS, StorageAccess.UNSET)


@dataclass(frozen=True)
class ResolvedItem:
    """What one file or folder resolves to, per action.

    `own_row` tells whether the item's own row decided (else a folder row above it, or
    no row).
    """

    path: str
    item_type: str
    values: Mapping[StorageAction, RowValue]
    own_row: bool


# Keyed by entry path: a folder's path ends with "/".
ResolvedAccess = Mapping[str, ResolvedItem]


def resolve_list(
    rows: Iterable[FileAccessRow], *, at_paths: Iterable[tuple[str, str]] = ()
) -> ResolvedAccess:
    """Resolve one list of rows: an item's own row decides, else the nearest folder row above it.

    Args:
        rows: The live rows of one surface or of one flow's Flow files.
        at_paths: More `(path, item_type)` items to resolve besides the rows' own.
    """
    own_rows = {
        entry_path(path, item_type): ResolvedItem(
            path=entry_path(path, item_type),
            item_type=item_type,
            values=dict(zip(_ACTIONS, flag_values, strict=True)),
            own_row=True,
        )
        for path, item_type, *flag_values in rows
    }
    item_types = {path: item.item_type for path, item in own_rows.items()}
    item_types.update((entry_path(path, item_type), item_type) for path, item_type in at_paths)
    return {path: _at(own_rows, path, item_type) for path, item_type in item_types.items()}


def merge_surfaces(lists: Sequence[ResolvedAccess]) -> ResolvedAccess:
    """Merge the resolved surfaces of one agent: any deny closes, else any allow gives, else nothing."""
    return _combine(lists, _strongest)


def resolve_surfaces(row_sets: Iterable[Iterable[FileAccessRow]]) -> ResolvedAccess:
    """Resolve the live rows of each surface of one agent alone, then merge them (`merge_surfaces`)."""
    return merge_surfaces([resolve_list(rows) for rows in row_sets])


def newly_allowed(before: ResolvedAccess, after: ResolvedAccess) -> ResolvedAccess:
    """Return what `after` allows that `before` did not: allow there, unset everywhere else.

    Both results are read on the union of their paths, so a row removed from a list, or
    one added under a folder with the values it inherits, is judged by what it changes.
    """
    return _combine([before, after], _allowed_anew)


def given_up_denies(before: ResolvedAccess, after: ResolvedAccess) -> ResolvedAccess:
    """Return what `before` denies and `after` no longer does: allow there, unset everywhere else.

    A deny holds back an allow another surface of the agent may give, so giving it up is
    judged as allowing what it held back, whatever the other surfaces allow.
    """
    return _combine([before, after], _freed)


def intersect(surfaces: ResolvedAccess, flow: ResolvedAccess) -> ResolvedAccess:
    """Return what an agent gets in a flow: an action only where its surfaces and the flow both allow it."""
    return _combine([surfaces, flow], _all_allow)


def narrow_to_picks(
    flow: ResolvedAccess, picked_paths: Iterable[str], *, view_only: bool
) -> ResolvedAccess:
    """Return what a code node gets: the flow's result at or under the entry paths it picks.

    Args:
        flow: The resolved Flow files of the node's flow, all of its rows.
        picked_paths: The entry paths of the rows the node picks.
        view_only: The node's slot takes View alone.
    """
    picked_paths = list(picked_paths)
    return {
        path: _view_only(item) if view_only else item
        for path, item in flow.items()
        if any(covers(picked, path) for picked in picked_paths)
    }


def to_entries(access: ResolvedAccess) -> CompiledFileAccess:
    """Turn a resolved result into the entries of one storage credential, sorted by path."""
    entries_by_path: dict[str, StorageAccessEntry] = {}
    for path in sorted(access):
        above = [
            entries_by_path[folder] for folder in _folders_above(path) if folder in entries_by_path
        ]
        given_above = frozenset().union(*(entry.allowed_actions for entry in above))
        closed_above = frozenset().union(*(entry.denied_actions for entry in above))
        actions = _ACTIONS if path.endswith("/") else _FILE_ACTIONS
        allowed = {
            action for action in actions if access[path].values[action] == StorageAccess.ALLOW
        }
        entry = StorageAccessEntry(
            path=path,
            allowed_actions=frozenset(allowed - given_above),
            denied_actions=frozenset(set(actions) - allowed) & (given_above - closed_above),
        )
        if entry.allowed_actions or entry.denied_actions:
            entries_by_path[path] = entry
    return CompiledFileAccess(entries=_without_covered_files(list(entries_by_path.values())))


def allowed_actions(item: ResolvedItem) -> frozenset[StorageAction]:
    """The actions `item` allows; List only on a folder, as on a file it gives nothing."""
    return _allowed(item.path, item.values)


def _allowed(path: str, values: Mapping[StorageAction, RowValue]) -> frozenset[StorageAction]:
    actions = _ACTIONS if path.endswith("/") else _FILE_ACTIONS
    return frozenset(action for action in actions if values[action] == StorageAccess.ALLOW)


def enforced(access: ResolvedAccess) -> ResolvedAccess:
    """Return what a credential of `access` (`to_entries`) gives: an allow only where storage grants it.

    An action allowed on an item inside a folder closed for it, itself inside a folder
    open for it, stays closed (the Deny above beats the Allow below), and List on a file
    gives nothing: both read as unset. Every other value is kept.
    """
    return {
        path: _given_only(item, allowed_actions(item) - _closed_inside_open_above(access, path))
        for path, item in access.items()
    }


def allowed_at(access: ResolvedAccess, path: str) -> frozenset[StorageAction]:
    """The actions `access` allows on `path`, read from its own item or the nearest folder above."""
    return _allowed(path, _values_at(access, path))


def allowed_above(access: ResolvedAccess, path: str) -> frozenset[StorageAction]:
    """The actions `access` allows on the folder `path` lies in; none for a path at the top."""
    folder = next(_folders_above(path), None)
    return allowed_at(access, folder) if folder else frozenset()


def allowed_at_or_inside(access: ResolvedAccess, path: str) -> frozenset[StorageAction]:
    """The actions `access` allows on `path` or, for a folder, on anything inside it."""
    return allowed_at(access, path).union(
        *(allowed_actions(item) for other, item in access.items() if covers(path, other))
    )


def differs_at_or_inside(
    first: ResolvedAccess,
    second: ResolvedAccess,
    path: str,
    actions: Iterable[StorageAction],
    *,
    allowed_only: bool = False,
) -> bool:
    """Whether two results give any of `actions` differently on `path` or, for a folder, on anything inside it.

    Compares a result over every row with one over the rows a reader can view: a
    difference means rows they cannot see change what they are shown.

    Args:
        allowed_only: Compare only whether each action is allowed, for a reader shown
            what is given; else every value, deny and unset told apart.
    """
    actions = list(actions)
    paths = {
        path,
        *(other for access in (first, second) for other in access if covers(path, other)),
    }

    def shown_at(access: ResolvedAccess, other: str) -> list:
        if allowed_only:
            allowed = allowed_at(access, other)
            return [action in allowed for action in actions]
        values = _values_at(access, other)
        return [values[action] for action in actions]

    return any(shown_at(first, other) != shown_at(second, other) for other in paths)


StorageLimitKind = Literal["names_visible_in_listing", "closed_inside_open"]


@dataclass(frozen=True)
class StorageLimit:
    """An action on an item that a storage credential cannot give as the rows resolve it.

    - `closed_inside_open`: allowed on the item, which lies inside a folder closed for it
      inside a folder open for it. The closed folder's Deny beats the item's Allow, so
      the item stays closed.
    - `names_visible_in_listing`: List is closed on the folder, but the nearest folder
      above it is listed. Listing that folder in full still shows the names inside this
      one; their content stays closed.
    """

    path: str
    action: StorageAction
    kind: StorageLimitKind


def storage_limits(access: ResolvedAccess) -> list[StorageLimit]:
    """Return what storage cannot give of `access` as resolved, by path, then action."""
    limits = []
    for path in sorted(access):
        item = access[path]
        blocked = allowed_actions(item) & _closed_inside_open_above(access, path)
        limits.extend(
            StorageLimit(path, action, "closed_inside_open")
            for action in _ACTIONS
            if action in blocked
        )
        if path.endswith("/") and item.values[StorageAction.LIST] != StorageAccess.ALLOW:
            nearest = next((folder for folder in _folders_above(path) if folder in access), None)
            if nearest is not None and _lists(access, nearest):
                limits.append(StorageLimit(path, StorageAction.LIST, "names_visible_in_listing"))
    return limits


def _lists(access: ResolvedAccess, folder: str) -> bool:
    """Whether a credential of `access` lets an agent list `folder`."""
    return StorageAction.LIST in allowed_actions(access[folder]) - _closed_inside_open_above(
        access, folder
    )


def _closed_inside_open_above(access: ResolvedAccess, path: str) -> frozenset[StorageAction]:
    """The actions a folder above `path` closes while a folder above that one opens them."""
    opened: set[StorageAction] = set()
    closed: set[StorageAction] = set()
    for folder in reversed(list(_folders_above(path))):
        if folder in access:
            allowed = allowed_actions(access[folder])
            closed |= opened - allowed
            opened |= allowed
    return frozenset(closed)


def _without_covered_files(entries: list[StorageAccessEntry]) -> tuple[StorageAccessEntry, ...]:
    """Drop each file entry an entry of a folder above it already covers, to keep the policy small."""
    folders = [entry for entry in entries if entry.path.endswith("/")]

    def covered(file: StorageAccessEntry) -> bool:
        return any(
            file.path.startswith(folder.path)
            and file.allowed_actions <= folder.allowed_actions
            and file.denied_actions <= folder.denied_actions
            for folder in folders
        )

    return tuple(entry for entry in entries if entry.path.endswith("/") or not covered(entry))


def covers(path: str, other: str) -> bool:
    """Whether `path` is `other`, or a folder `other` lies in."""
    return other == path or (path.endswith("/") and other.startswith(path))


def _folders_above(path: str) -> Iterator[str]:
    """The entry paths of the folders `path` lies in, nearest first."""
    segments = path.removesuffix("/").split("/")[:-1]
    for depth in range(len(segments), 0, -1):
        yield "/".join(segments[:depth]) + "/"


def _at(access: ResolvedAccess, path: str, item_type: str) -> ResolvedItem:
    """Resolve `path` within one list: its own item, else the nearest folder item above it."""
    if path in access:
        return access[path]
    return ResolvedItem(
        path=path, item_type=item_type, values=_values_at(access, path), own_row=False
    )


def _values_at(access: ResolvedAccess, path: str) -> Mapping[StorageAction, RowValue]:
    """The values `path` resolves to within one list.

    The nearest folder item above holds the values of the nearest folder row above, so a
    resolved list resolves further paths alone.
    """
    if path in access:
        return access[path].values
    nearest = next((access[folder] for folder in _folders_above(path) if folder in access), None)
    return nearest.values if nearest else _NOTHING


def _combine(
    lists: Sequence[ResolvedAccess], combine_values: Callable[[list[RowValue]], RowValue]
) -> ResolvedAccess:
    """Resolve every list on the union of their paths and combine them per item and action."""
    item_types = {path: item.item_type for access in lists for path, item in access.items()}
    combined = {}
    for path, item_type in item_types.items():
        items = [_at(access, path, item_type) for access in lists]
        combined[path] = ResolvedItem(
            path=path,
            item_type=item_type,
            values={
                action: combine_values([item.values[action] for item in items])
                for action in _ACTIONS
            },
            own_row=any(item.own_row for item in items),
        )
    return combined


def _strongest(values: list[RowValue]) -> RowValue:
    if StorageAccess.DENY in values:
        return StorageAccess.DENY
    return StorageAccess.ALLOW if StorageAccess.ALLOW in values else StorageAccess.UNSET


def _all_allow(values: list[RowValue]) -> RowValue:
    if all(value == StorageAccess.ALLOW for value in values):
        return StorageAccess.ALLOW
    # Keep a surface's deny visible to editors; either way the action stays closed.
    return StorageAccess.DENY if StorageAccess.DENY in values else StorageAccess.UNSET


def _allowed_anew(values: list[RowValue]) -> RowValue:
    before, after = values
    gained = after == StorageAccess.ALLOW and before != StorageAccess.ALLOW
    return StorageAccess.ALLOW if gained else StorageAccess.UNSET


def _freed(values: list[RowValue]) -> RowValue:
    before, after = values
    freed = before == StorageAccess.DENY and after != StorageAccess.DENY
    return StorageAccess.ALLOW if freed else StorageAccess.UNSET


def _given_only(item: ResolvedItem, given: frozenset[StorageAction]) -> ResolvedItem:
    """`item` with each allow it does not give read as unset."""
    return replace(
        item,
        values={
            action: StorageAccess.UNSET
            if value == StorageAccess.ALLOW and action not in given
            else value
            for action, value in item.values.items()
        },
    )


def _view_only(item: ResolvedItem) -> ResolvedItem:
    return replace(
        item,
        values={
            action: value if action == StorageAction.READ else StorageAccess.UNSET
            for action, value in item.values.items()
        },
    )
