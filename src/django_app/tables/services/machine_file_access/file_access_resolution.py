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
stays closed. List on a file gives nothing.
"""

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from agents.models.surface_models import StorageAccess
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from tables.services.machine_file_access.compiler import (
    CompiledFileAccess,
    FileAccessRow,
    _entry_path,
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
    no row). `hidden` tells whether a row the reader cannot see decided the values.
    """

    path: str
    item_type: str
    values: Mapping[StorageAction, RowValue]
    own_row: bool
    hidden: bool = False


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
        _entry_path(path, item_type): ResolvedItem(
            path=_entry_path(path, item_type),
            item_type=item_type,
            values=dict(zip(_ACTIONS, flag_values, strict=True)),
            own_row=True,
        )
        for path, item_type, *flag_values in rows
    }
    item_types = {path: item.item_type for path, item in own_rows.items()}
    item_types.update((_entry_path(path, item_type), item_type) for path, item_type in at_paths)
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
        if any(_covers(picked, path) for picked in picked_paths)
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


def _covers(path: str, other: str) -> bool:
    """Whether `path` is `other`, or a folder `other` lies in."""
    return other == path or (path.endswith("/") and other.startswith(path))


def _folders_above(path: str) -> Iterator[str]:
    """The entry paths of the folders `path` lies in, nearest first."""
    segments = path.removesuffix("/").split("/")[:-1]
    for depth in range(len(segments), 0, -1):
        yield "/".join(segments[:depth]) + "/"


def _at(access: ResolvedAccess, path: str, item_type: str) -> ResolvedItem:
    """Resolve `path` within one list: its own item, else the nearest folder item above it.

    The nearest folder item above holds the values of the nearest folder row above, so a
    resolved list resolves further paths alone.
    """
    if path in access:
        return access[path]
    nearest = next((access[folder] for folder in _folders_above(path) if folder in access), None)
    return ResolvedItem(
        path=path,
        item_type=item_type,
        values=nearest.values if nearest else _NOTHING,
        own_row=False,
        hidden=nearest.hidden if nearest else False,
    )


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
            hidden=any(item.hidden for item in items),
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


def _view_only(item: ResolvedItem) -> ResolvedItem:
    return replace(
        item,
        values={
            action: value if action == StorageAction.READ else StorageAccess.UNSET
            for action, value in item.values.items()
        },
    )
