"""Deterministic package archives: the same files always give the same bytes."""

import io
import os
import secrets
import shutil
import zipfile
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from epicstaff_plugin.package_layout import CONTENTS_FILE_NAME, SIGNATURE_FILE_NAME, PackageArchive

ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
FILE_MODE = 0o100644
_UNIX_CREATOR = 3
_COPY_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class ArchiveEntry:
    """A file to write into a package: its path in the archive and how to read it."""

    path: str
    open: Callable[[], AbstractContextManager[BinaryIO]]


def write_package(destination: Path, entries: Iterable[ArchiveEntry]) -> None:
    """Write `entries` to `destination` as a deterministic zip, replacing it atomically.

    Entries are sorted by path; every entry gets the 1980-01-01 00:00:00 timestamp, mode
    0644 and deflate compression, so the bytes depend only on the files' paths and content.
    """
    temporary = destination.with_name(f".{destination.name}.{secrets.token_hex(4)}.tmp")
    try:
        with zipfile.ZipFile(temporary, "w") as archive:
            for entry in sorted(entries, key=lambda entry: entry.path):
                info = zipfile.ZipInfo(entry.path, date_time=ZIP_TIMESTAMP)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = _UNIX_CREATOR
                info.external_attr = FILE_MODE << 16
                with entry.open() as source, archive.open(info, "w") as target:
                    shutil.copyfileobj(source, target, _COPY_CHUNK_BYTES)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def write_signed_copy(
    source: Path, package: PackageArchive, signature: str, destination: Path
) -> None:
    """Write `package`, read from the file `source`, to `destination` with `signature`.

    Every file `CONTENTS.json` lists is copied from `source` as it is, so the signature stays
    valid for the copy; a signature `source` held is replaced. `destination` may be `source`:
    it is replaced only once `source` is closed again, which Windows needs.
    """
    with zipfile.ZipFile(source) as archive:
        entries = [_member_entry(archive, file.path) for file in package.files]
        entries.append(_bytes_entry(CONTENTS_FILE_NAME, package.contents))
        entries.append(_bytes_entry(SIGNATURE_FILE_NAME, signature.encode("utf-8")))
        staged = destination.with_name(f".{destination.name}.{secrets.token_hex(4)}.signed")
        try:
            write_package(staged, entries)
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
    try:
        os.replace(staged, destination)
    finally:
        staged.unlink(missing_ok=True)


def _member_entry(archive: zipfile.ZipFile, path: str) -> ArchiveEntry:
    return ArchiveEntry(path, lambda: archive.open(path))


def _bytes_entry(path: str, data: bytes) -> ArchiveEntry:
    return ArchiveEntry(path, lambda: io.BytesIO(data))
