"""The cap of an agent's file access by its flow's Flow files.

An agent or task node gets, per file and action, what its surfaces give it (deny wins)
and its flow's Flow files give too. A flow only narrows what surfaces give.
"""

from collections.abc import Iterable

from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from tables.services.machine_file_access.compiler import (
    CompiledFileAccess,
    FileAccessRow,
    MachineFileAccessCompiler,
    _without_covered_files,
)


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
