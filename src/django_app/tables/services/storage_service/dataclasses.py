from __future__ import annotations

from collections.abc import Iterator
from dataclasses import asdict, dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class FileListItem:
    """Single entry returned by list_(): a file or folder."""

    id: int | None
    name: str
    type: Literal["file", "folder"]
    size: int
    modified: str | None
    is_empty: bool
    created_by: int | None = None
    created_at: str | None = None
    last_edited_by: int | None = None
    last_edited_at: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class FileInfo:
    """Metadata returned by info()."""

    id: int | None
    name: str
    path: str
    size: int
    content_type: str
    modified: str
    created_by: int | None = None
    created_at: str | None = None
    last_edited_by: int | None = None
    last_edited_at: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class FolderInfo:
    """Metadata returned by info() for folders."""

    id: int | None
    name: str
    path: str
    modified: str
    created_by: int | None = None
    created_at: str | None = None
    last_edited_by: int | None = None
    last_edited_at: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class PurgedBinEntry:
    """A storage recycle bin entry purged to make room for a write; sent in its response."""

    name: str  # the entry's org-relative path; a folder's ends in "/"
    size: int  # bytes freed: a folder's counts everything deleted with it


@dataclass(frozen=True, slots=True)
class BinPurgeGrant:
    """Leave for a write that doesn't fit the quota to purge the org's oldest storage bin entries.

    The view grants it from the request (see StorageBinPurgeAccess); a write without one
    fails with 413 and purges nothing. `actor` names who caused the purge in its log: the
    user, and the API key if one was used.
    """

    actor: str


@dataclass(frozen=True, slots=True)
class FileDownload:
    """Result of download(): the whole file's bytes."""

    content: bytes


@dataclass(frozen=True, slots=True)
class ObjectStream:
    """An opened object, or a byte range of it, ready to be sent without buffering it whole.

    `content_length` is the byte count `chunks` yields; `content_range` ("bytes 2-5/10") is
    set only when a range was read. `chunks` holds the storage connection open until it is
    exhausted or closed.
    """

    chunks: Iterator[bytes]
    content_length: int
    content_range: str | None = None


@dataclass(frozen=True, slots=True)
class TreeNode:
    id: int | None
    name: str
    path: str
    type: Literal["file", "folder"]
    size: int
    modified: str | None
    children: list[TreeNode] | None  # None for files, list for folders (possibly empty)
    created_by: int | None = None
    created_at: str | None = None
    last_edited_by: int | None = None
    last_edited_at: str | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "path": self.path,
            "type": self.type,
            "size": self.size,
            "modified": self.modified,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "last_edited_by": self.last_edited_by,
            "last_edited_at": self.last_edited_at,
            "children": (
                [child.to_dict() for child in self.children] if self.children is not None else None
            ),
        }
