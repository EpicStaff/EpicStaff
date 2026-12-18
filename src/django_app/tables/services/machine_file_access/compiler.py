import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from agents.models.surface_models import StorageAccess
from rbac.access.entity_permissions.kinds import FILE_ACCESS_FLAGS
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction

# One row of a machine's file access (a surface's storage item, or a row of its flow's
# Flow files as a node gets it by picking it): (path, item_type, can_list, can_view,
# can_edit, can_delete), the flags holding `StorageAccess` values.
FileAccessRow = tuple[str, str, str, str, str, str]

_FOLDER = "folder"

# Deny wins over allow, and allow over unset, wherever several rows meet on one file.
_PRECEDENCE = {StorageAccess.UNSET: 0, StorageAccess.ALLOW: 1, StorageAccess.DENY: 2}


@dataclass(frozen=True)
class CompiledFileAccess:
    """The entries one storage credential grants, sorted by path, one per path."""

    entries: tuple[StorageAccessEntry, ...]

    @property
    def key(self) -> str:
        """Stable identifier of the entries: equal lists get equal keys and share one account."""
        canonical = [
            [entry.path, sorted(entry.allowed_actions), sorted(entry.denied_actions)]
            for entry in self.entries
        ]
        return hashlib.sha256(json.dumps(canonical, separators=(",", ":")).encode()).hexdigest()


def register_storage_access(
    access: CompiledFileAccess, storage_access_by_key: dict[str, list[StorageAccessEntry]] | None
) -> str:
    """Record `access` under its key in `storage_access_by_key`, when given, and return the key."""
    if storage_access_by_key is not None:
        storage_access_by_key.setdefault(access.key, list(access.entries))
    return access.key


class MachineFileAccessCompiler:
    """Turns the file access rows of machines into the entries of their storage credential.

    Makes no decision of its own: every allowed or denied action of an entry is a flag of
    a row. It only drops what changes nothing: unset flags, and a file whose folder's
    entry already allows at least as much and denies at least as much.
    """

    def compile(self, rows: Iterable[FileAccessRow]) -> CompiledFileAccess:
        """Compile one set of file access rows (a surface's storage items, a node's picks)."""
        return self.compile_combined([rows])

    def compile_combined(self, row_sets: Iterable[Iterable[FileAccessRow]]) -> CompiledFileAccess:
        """Compile several lists of one machine (an agent node's listed surfaces and its own) into one.

        Per file and flag, deny wins over allow and allow over unset.
        """
        flag_values_by_path: dict[str, list[str]] = {}
        for rows in row_sets:
            for path, item_type, *flag_values in rows:
                strongest = flag_values_by_path.setdefault(
                    _entry_path(path, item_type), [StorageAccess.UNSET] * len(FILE_ACCESS_FLAGS)
                )
                for index, value in enumerate(flag_values):
                    if _PRECEDENCE[value] > _PRECEDENCE[strongest[index]]:
                        strongest[index] = value
        entries = [
            _entry(path, flag_values) for path, flag_values in sorted(flag_values_by_path.items())
        ]
        return CompiledFileAccess(
            entries=_without_covered_files(
                [entry for entry in entries if entry.allowed_actions or entry.denied_actions]
            )
        )


def _entry_path(path: str, item_type: str) -> str:
    # A folder's path ends with "/": the storage policy reads a path without it as one file,
    # so a deny on the folder would not reach its contents.
    return path if item_type != _FOLDER or path.endswith("/") else f"{path}/"


def _is_normalized_path(path: str) -> bool:
    """Whether a stored path names exactly the key a storage credential would grant for it.

    It must be written as normalization writes it: no `..`, `.` or empty segment (`//`, a
    leading "/"), no surrounding blanks; a folder's one final "/" is allowed. The ceiling
    judges a path as written, so a path normalization would change is never granted.
    """
    segments = path.removesuffix("/").split("/")
    return path == path.strip() and all(segment not in ("", ".", "..") for segment in segments)


def _entry(path: str, flag_values: Sequence[str]) -> StorageAccessEntry:
    def actions_set_to(value: str) -> frozenset:
        return frozenset(
            flag.storage_action
            for flag, flag_value in zip(FILE_ACCESS_FLAGS, flag_values, strict=True)
            if flag_value == value
        )

    return StorageAccessEntry(
        path=path,
        allowed_actions=actions_set_to(StorageAccess.ALLOW),
        denied_actions=actions_set_to(StorageAccess.DENY),
    )


def _flag_value(entry: StorageAccessEntry, action: StorageAction) -> str:
    """The flag of a file access row that gives `entry` this action: allow, deny or unset."""
    if action in entry.denied_actions:
        return StorageAccess.DENY.value
    return (StorageAccess.ALLOW if action in entry.allowed_actions else StorageAccess.UNSET).value


def _row_of_entry(entry: StorageAccessEntry, path: str, item_type: str) -> FileAccessRow:
    """The row of the file or folder stored at `path` that compiles to `entry`: the inverse of `_entry`."""
    return (
        path,
        item_type,
        *(_flag_value(entry, flag.storage_action) for flag in FILE_ACCESS_FLAGS),
    )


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
