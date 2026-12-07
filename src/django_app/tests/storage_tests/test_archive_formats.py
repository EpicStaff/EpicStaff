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


@pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_inspect_accepts_a_zip_in_a_less_common_supported_method(method):
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=method) as archive:
        archive.writestr("a.txt", "data" * 100)
    assert _inspect(buffer.getvalue(), "ok.zip") == []


# Encrypted, damaged, deflate64, zip-slip in a ZIP and tar header bombs are pinned at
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
