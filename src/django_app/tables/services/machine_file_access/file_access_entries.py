"""The shapes machine file access is resolved from and into.

Rows go into the resolver (`file_access_resolution`): a surface's storage items, or the
rows of a flow's Flow files (`FileAccessRow`). The entries of one storage credential
come out of it (`CompiledFileAccess`), each on a path as `entry_path` writes it.
"""

import hashlib
import json
from dataclasses import dataclass

from src.shared.models.storage_scope import StorageAccessEntry

# One row of a machine's file access (a surface's storage item, or a row of its flow's
# Flow files): (path, item_type, can_list, can_view, can_edit, can_delete), the flags
# holding `StorageAccess` values.
FileAccessRow = tuple[str, str, str, str, str, str]

_FOLDER = "folder"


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


def entry_path(path: str, item_type: str) -> str:
    """The path of a file or folder as an entry names it: a folder's ends with "/".

    The storage policy reads a path without the "/" as one file, so a deny on the folder
    would not reach its contents.
    """
    return path if item_type != _FOLDER or path.endswith("/") else f"{path}/"


def is_normalized_path(path: str) -> bool:
    """Whether a stored path names exactly the key a storage credential would grant for it.

    It must be written as normalization writes it: no `..`, `.` or empty segment (`//`, a
    leading "/"), no surrounding blanks; a folder's one final "/" is allowed. The ceiling
    judges a path as written, so a path normalization would change is never granted.
    """
    segments = path.removesuffix("/").split("/")
    return path == path.strip() and all(segment not in ("", ".", "..") for segment in segments)
