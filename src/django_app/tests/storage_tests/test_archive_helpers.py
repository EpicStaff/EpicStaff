"""Security properties of the streaming archive iterator.

`iter_archive_members` is the second layer behind the pre-flight inspection: it
guards itself, so a caller reaching extraction directly still cannot escape the
target folder, follow a link or run past its budget. Byte budgets are asserted by
draining the readers, since accounting happens as the member is read.
"""

import tarfile
import zipfile
from io import BytesIO

import pytest

from tables.services.storage_service.archive_unpacking.extraction import iter_archive_members
from tables.services.storage_service.archive_unpacking.extraction_guard import (
    ArchiveExtractionGuard,
    ArchiveLimitExceeded,
)


def _guard(*, max_entries=1_000, max_total_bytes=10_000_000) -> ArchiveExtractionGuard:
    return ArchiveExtractionGuard(max_entries=max_entries, max_total_bytes=max_total_bytes)


def _names(archive, guard=None) -> list[str]:
    """Iterate without reading member bytes (name-level checks)."""
    return [name for name, _ in iter_archive_members(archive, guard or _guard())]


def _drain(archive, guard) -> list[str]:
    """Iterate and read every member, so the guard accounts their bytes."""
    names = []
    for name, reader in iter_archive_members(archive, guard):
        while reader.read(64 * 1024):
            pass
        names.append(name)
    return names


def _zip(members: dict[str, bytes], compression=zipfile.ZIP_STORED) -> BytesIO:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    buf.seek(0)
    return buf


def _tar(members, mode="w:gz") -> BytesIO:
    """members: (name, member type, bytes or None, linkname or None)."""
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as tf:
        for name, member_type, data, linkname in members:
            info = tarfile.TarInfo(name)
            info.type = member_type
            if linkname:
                info.linkname = linkname
            if data is None:
                tf.addfile(info)
            else:
                info.size = len(data)
                tf.addfile(info, BytesIO(data))
    buf.seek(0)
    return buf


@pytest.mark.parametrize(
    "make_archive",
    [
        lambda: _tar([("../evil", tarfile.REGTYPE, b"evil", None)], mode="w"),
        lambda: _zip({"/etc/passwd": b"evil"}),
        lambda: _zip({"\\\\server\\share\\x": b"evil"}),
    ],
    ids=["tar-parent-traversal", "zip-absolute", "zip-unc"],
)
def test_a_member_escaping_the_target_folder_is_rejected(make_archive):
    with pytest.raises(ValueError, match="escapes the target folder"):
        _names(make_archive())


@pytest.mark.parametrize("link_type", [tarfile.SYMTYPE, tarfile.LNKTYPE], ids=["symlink", "hardlink"])
def test_a_tar_link_member_is_rejected_even_with_a_safe_name(link_type):
    archive = _tar([("safe_name.txt", link_type, None, "../../etc/passwd")], mode="w")
    with pytest.raises(ValueError, match="symlink or hardlink"):
        _names(archive)


def test_a_fifo_member_is_rejected():
    archive = _tar([("ok.txt", tarfile.REGTYPE, b"x", None), ("dev", tarfile.FIFOTYPE, None, None)])
    with pytest.raises(ValueError, match="not a plain file or folder"):
        _names(archive)


@pytest.mark.parametrize(
    "make_archive",
    [
        lambda: _zip({f"f{index}.txt": b"tiny" for index in range(3)}),
        # folders count too
        lambda: _tar([(f"d{index}", tarfile.DIRTYPE, None, None) for index in range(3)]),
    ],
    ids=["zip-files", "tar-folders"],
)
def test_every_member_counts_toward_the_entry_cap(make_archive):
    with pytest.raises(ArchiveLimitExceeded, match="more than 2 entries"):
        _names(make_archive(), _guard(max_entries=2))


@pytest.mark.parametrize(
    "make_archive",
    [
        lambda: _zip({"zeros.bin": b"\0" * 500_000}, zipfile.ZIP_DEFLATED),
        lambda: _tar([("zeros.bin", tarfile.REGTYPE, b"\0" * 500_000, None)]),
        # each member is legal alone; only their sum is over the total
        lambda: _zip({f"f{index}.txt": b"x" * 400 for index in range(3)}),
    ],
    ids=["zip-bomb", "tar-bomb", "budget-spans-all-members"],
)
def test_extraction_past_the_byte_budget_is_rejected(make_archive):
    with pytest.raises(ArchiveLimitExceeded, match="bytes"):
        _drain(make_archive(), _guard(max_total_bytes=1_000))
