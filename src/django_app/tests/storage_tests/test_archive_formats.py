"""inspect_archive, the one pre-flight run before anything of an archive is
written, and the name routing that sends a file to it. The tar header bounds it
relies on are covered by test_archive_readers."""

import re
import tarfile
import zipfile
from io import BytesIO

import pytest

from tables.exceptions import StorageQuotaExceeded
from tables.services.storage_service.archive_unpacking.inspection import inspect_archive
from tables.services.storage_service.archive_unpacking.names import is_archive_name
from tests.storage_tests.in_memory_backend import zip_bytes


# every tar alias the old content-sniffing upload extracted must stay routed
ARCHIVE_NAMES = (
    "a.zip",
    "a.TGZ",
    "x.tar",
    "x.tgz",
    "x.taz",
    "x.tar.gz",
    "x.tar.bz2",
    "x.tbz",
    "x.tbz2",
    "x.tar.xz",
    "x.txz",
)


def test_routing_by_name():
    assert [name for name in ARCHIVE_NAMES if not is_archive_name(name)] == []
    assert [name for name in ("a.txt", "a.docx", "a.jar") if is_archive_name(name)] == []


def _tar(members: dict[str, bytes]) -> bytes:
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, BytesIO(data))
    return buffer.getvalue()


def _tar_of(members, *, tar_format=tarfile.GNU_FORMAT) -> bytes:
    """members: (TarInfo, bytes | None)."""
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", format=tar_format) as archive:
        for info, data in members:
            if data is None:
                archive.addfile(info)
            else:
                info.size = len(data)
                archive.addfile(info, BytesIO(data))
    return buffer.getvalue()


def _typed(name: str, member_type: bytes) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type = member_type
    return info


def _inspect(raw: bytes, filename="a.zip", *, max_entries=100, free_bytes=10_000):
    return inspect_archive(
        BytesIO(raw),
        filename,
        max_entries=max_entries,
        free_bytes=free_bytes,
        is_blocked=lambda name: name.endswith(".exe"),
    )




def _garbage_end_record() -> bytes:
    raw = bytearray(zip_bytes({"f0.txt": b"", "f1.txt": b""}))
    end_record = raw.rfind(b"PK\x05\x06")
    raw[end_record + 12 : end_record + 20] = b"\xff" * 8  # directory size and offset
    return bytes(raw)


def _with_compression_method(method: int) -> bytes:
    """Set the compression method in the local and the central header of the one entry."""
    data = bytearray(zip_bytes({"a.txt": b"data"}))
    data[8:10] = method.to_bytes(2, "little")
    directory = data.find(b"PK\x01\x02")
    data[directory + 10 : directory + 12] = method.to_bytes(2, "little")
    return bytes(data)


def _pax_sparse_tar() -> bytes:
    info = tarfile.TarInfo("sparse.bin")
    info.pax_headers = {
        "GNU.sparse.map": "0,1",
        "GNU.sparse.name": "sparse.bin",
        "GNU.sparse.size": "1",
    }
    return _tar_of([(info, b"x")], tar_format=tarfile.PAX_FORMAT)


def _tar_with_member_type(member_type: bytes) -> bytes:
    return _tar_of([(tarfile.TarInfo("ok.txt"), b"x"), (_typed("odd", member_type), None)])


# Encrypted, damaged, deflate64, bzip2, LZMA, zip-slip in a ZIP and tar header bombs are pinned at
# the upload service (test_upload_stream_service); links and entry caps at the
# validator (test_archive_listing_is_bounded).
@pytest.mark.parametrize(
    ("raw", "filename", "match"),
    [
        (_garbage_end_record(), "garbage.zip", "damaged or unreadable"),
        (_tar({"../evil.txt": b"x"}), "a.tar.gz", "escapes the target folder"),
        (zip_bytes({}), "empty.zip", "is empty"),
        (zip_bytes({"new\nline.txt": b"x"}), "a.zip", "control character"),
        (zip_bytes({"a": b"file", "a/b": b"child"}), "a.zip", "same name"),
        (_with_compression_method(99), "odd.zip", r"unsupported method \(99\)"),
        (_pax_sparse_tar(), "sparse.tar.gz", "not a plain file or folder"),
        (_tar_with_member_type(tarfile.FIFOTYPE), "odd.tar.gz", "not a plain file or folder"),
        (_tar_with_member_type(b"Z"), "odd.tar.gz", "not a plain file or folder"),
    ],
    ids=[
        "garbage-end-record",
        "tar-slip",
        "empty",
        "control-character",
        "file-and-folder-same-name",
        "unknown-method",
        "pax-sparse",
        "fifo",
        "unknown-member-type",
    ],
)
def test_inspect_rejects(raw, filename, match):
    with pytest.raises(ValueError, match=match):
        _inspect(raw, filename)


@pytest.mark.parametrize(
    ("pack", "member_name"),
    # each is stored as "...run.exe" once the name is normalized
    [(zip_bytes, "run.exe/."), (zip_bytes, "run.exe\\."), (_tar, "dir/run.exe/.")],
    ids=["zip-slash-dot", "zip-backslash-dot", "tar-nested"],
)
def test_inspect_rejects_an_executable_whose_extension_appears_only_after_normalizing(
    pack, member_name
):
    with pytest.raises(ValueError, match="contains executable files: " + re.escape(member_name)):
        _inspect(pack({member_name: b"MZ"}))


def test_the_unpacked_size_is_bounded_only_by_the_free_space():
    raw = _tar({"big.bin": b"x" * 5_000})
    assert _inspect(raw, "a.tar.gz", free_bytes=5_000) == []
    with pytest.raises(StorageQuotaExceeded):
        _inspect(raw, "a.tar.gz", free_bytes=4_999)


def test_too_many_zip_entries_are_rejected_before_the_directory_is_built(monkeypatch):
    def _must_not_run(*_args, **_kwargs):
        raise AssertionError("ZipFile was built for an over-limit archive")

    monkeypatch.setattr(zipfile.ZipFile, "_RealGetContents", _must_not_run)
    raw = zip_bytes({f"f{index}.txt": b"" for index in range(10)})
    with pytest.raises(ValueError, match="more than 3 entries"):
        _inspect(raw, "many.zip", max_entries=3)


def _zip_with_entry(name: str) -> bytes:
    return zip_bytes({name: b"x"})


def _tar_with_entry(name: str) -> bytes:
    return _tar_of([(tarfile.TarInfo(name), b"x")], tar_format=tarfile.PAX_FORMAT)


@pytest.mark.parametrize("pack", [_zip_with_entry, _tar_with_entry], ids=["zip", "tar"])
@pytest.mark.parametrize(
    "name",
    ["a/" * 600 + "x.txt", "é/" * 400 + "x.txt"],
    ids=["over-1000-characters", "over-1024-bytes-under-1000-characters"],
)
def test_inspect_rejects_an_entry_name_longer_than_a_storage_path_allows(pack, name):
    with pytest.raises(ValueError, match="Path is longer than"):
        _inspect(pack(name), "long.zip" if pack is _zip_with_entry else "long.tar.gz")


@pytest.mark.parametrize("pack", [_zip_with_entry, _tar_with_entry], ids=["zip", "tar"])
def test_inspect_accepts_an_entry_name_of_exactly_1000_characters(pack):
    name = "a/" * 497 + "xy.txt"
    assert len(name) == 1000
    filename = "ok.zip" if pack is _zip_with_entry else "ok.tar.gz"
    assert _inspect(pack(name), filename) == []


@pytest.mark.parametrize(
    "members",
    [
        {"a": b"f", "a/b.txt": b"c"},
        {"a/b.txt": b"c", "a": b"f"},
    ],
    ids=["file-first", "folder-first"],
)
def test_inspect_detects_a_file_and_a_folder_with_the_same_name(members):
    with pytest.raises(ValueError, match="has a file and a folder with the same name"):
        _inspect(zip_bytes(members))


def test_inspect_detects_a_file_with_the_name_of_a_folder_entry():
    raw = zip_bytes({"a": b"f", "a/": b""})
    with pytest.raises(ValueError, match="has a file and a folder with the same name"):
        _inspect(raw)


def _zip_of_entries(entries: list[tuple[str, bytes]]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries:
            archive.writestr(zipfile.ZipInfo(name), data)
    return buffer.getvalue()


def _tar_of_entries(entries: list[tuple[str, bytes]]) -> bytes:
    members = []
    for name, data in entries:
        if name.endswith("/"):
            members.append((_typed(name.rstrip("/"), tarfile.DIRTYPE), None))
        else:
            members.append((tarfile.TarInfo(name), data))
    return _tar_of(members)


@pytest.mark.parametrize(
    ("pack", "filename"),
    [(_zip_of_entries, "a.zip"), (_tar_of_entries, "a.tar.gz")],
    ids=["zip", "tar"],
)
@pytest.mark.parametrize(
    "entries",
    [
        [("a", b"f"), ("a/b/", b"")],
        [("a/b/", b""), ("a", b"f")],
    ],
    ids=["file-first", "folder-first"],
)
def test_inspect_detects_a_file_with_the_name_of_an_ancestor_of_an_empty_folder(
    pack, filename, entries
):
    with pytest.raises(ValueError, match="has a file and a folder with the same name"):
        _inspect(pack(entries), filename)


def test_inspect_does_not_confuse_names_sorting_between_a_file_and_its_would_be_folder():
    raw = zip_bytes(
        {"a": b"1", "a.txt": b"2", "a-b/c.txt": b"3", "a b/c.txt": b"4", "a0/d.txt": b"5"}
    )
    assert _inspect(raw) == []
