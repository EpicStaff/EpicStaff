"""The cap of an agent's file access by its flow's Flow files.

An agent or task node gets, per file and action, what its surfaces give it (deny wins)
and its flow's Flow files give too. A flow only narrows what surfaces give. Run start
builds the node's credential from the cap (`capped_by_flow_files`); a save judges what
the node gets as rows (`effective_rows`).
"""

from collections.abc import Iterable
from itertools import chain

from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from tables.services.machine_file_access.compiler import (
    CompiledFileAccess,
    FileAccessRow,
    MachineFileAccessCompiler,
    _entry_path,
    _row_of_entry,
    _without_covered_files,
)


def effective_rows(
    surface_rows: Iterable[Iterable[FileAccessRow]], flow_rows: Iterable[FileAccessRow]
) -> list[FileAccessRow]:
    """Return what an agent or task node gets in its flow, as rows the ceiling judges.

    The node's surfaces are compiled as one (deny wins) and capped by the flow's rows
    (`capped_by_flow_files`), as its run's credential is. Each entry of the result
    becomes one row on the file or folder it names, as that path is stored: its allowed
    actions are what the node may do there, its denied ones what it may not.

    Args:
        surface_rows: The rows of each surface the node combines: the general surfaces it
            lists and its local surface, as stored or as a save will store them.
        flow_rows: The rows of the node's flow (`FlowFilesOfRun.rows`).
    """
    surface_rows = [list(rows) for rows in surface_rows]
    flow_rows = list(flow_rows)
    access = capped_by_flow_files(
        MachineFileAccessCompiler().compile_combined(surface_rows), flow_rows
    )
    # Each entry's path is a surface row's or a flow row's: the narrower one where they met.
    stored_by_entry_path = {
        _entry_path(path, item_type): (path, item_type)
        for path, item_type, *_ in chain(*surface_rows, flow_rows)
    }
    return [_row_of_entry(entry, *stored_by_entry_path[entry.path]) for entry in access.entries]


def capped_by_flow_files(
    access: CompiledFileAccess, flow_rows: Iterable[FileAccessRow]
) -> CompiledFileAccess:
    """Return what `access` leaves a machine in a flow whose Flow files are `flow_rows`.

    Where an entry of `access` and a row meet (one path covers the other), the narrower
    path gets the actions both allow: an action is allowed on a file only when an entry
    and a row above or on that file both allow it. What `access` denies stays denied on
    the same path, whatever the rows hold. An entry that allowed something and meets no
    row is gone.

    Args:
        access: The compiled surfaces of the machine.
        flow_rows: The rows of the flow; a row only allows.
    """
    rows = MachineFileAccessCompiler().compile(flow_rows).entries
    allowed_by_path: dict[str, frozenset[StorageAction]] = {}
    for entry in access.entries:
        for row in rows:
            path = _narrower_path(entry.path, row.path)
            allowed = entry.allowed_actions & row.allowed_actions
            if path is not None and allowed:
                allowed_by_path[path] = allowed_by_path.get(path, frozenset()) | allowed
    denied_by_path = {
        entry.path: entry.denied_actions for entry in access.entries if entry.denied_actions
    }
    entries = [
        StorageAccessEntry(
            path=path,
            # A deny wins on its own path, also over what a broader entry brought there.
            allowed_actions=allowed_by_path.get(path, frozenset())
            - denied_by_path.get(path, frozenset()),
            denied_actions=denied_by_path.get(path, frozenset()),
        )
        for path in sorted({*allowed_by_path, *denied_by_path})
    ]
    return CompiledFileAccess(entries=_without_covered_files(entries))


def _narrower_path(path: str, other: str) -> str | None:
    """The one of two paths the other covers; None when neither lies in the other."""
    if _covers(other, path):
        return path
    return other if _covers(path, other) else None


def _covers(path: str, other: str) -> bool:
    """Whether `path` is `other`, or a folder `other` lies in."""
    return other == path or (path.endswith("/") and other.startswith(path))
