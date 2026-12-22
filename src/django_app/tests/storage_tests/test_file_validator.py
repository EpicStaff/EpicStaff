"""The upload validator refuses executables, unsupported archives and oversized uploads.

nginx caps a request body at 50M but nothing below it bounded a storage upload, so the
validator caps each file, the batch total and an archive's declared expansion, and one
400 reports every violation at once. Real Django uploads, real archives.
"""

import tarfile
import zipfile
from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.exceptions import ValidationError

from tables.constants.upload_limits import UploadLimits
from tables.serializers.storage_serializers import StorageRenameSerializer
from tables.validators.file_upload_validator import FileValidator


def _limited(**overrides):
    """A validator with tiny caps, so fixtures stay small."""
    limits = {
        "max_file_bytes": 1_000,
        "max_total_bytes": 10_000,
        "max_archive_entries": 1_000,
        "max_archive_uncompressed_bytes": 1_000_000,
    }
    limits.update(overrides)
    return FileValidator(limits=UploadLimits(**limits))


def _zip_with(entries, compression=zipfile.ZIP_DEFLATED):
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return buffer.getvalue()


def _tar_with(entries, mode="w"):
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode=mode) as archive:
        for name, data in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            archive.addfile(info, BytesIO(data))
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("filename", "rejected"),
    [
        ("VIRUS.EXE", True),
        ("run.sh", True),
        ("data.rar", True),
        ("data.7z", True),
        ("tool.exe.", True),
        ("tool.exe ", True),
        ("data.rar.", True),
        ("notes.txt", False),
        ("archive.zip", False),
        ("Report v1.", False),
    ],
)
def test_validate_name_refuses_executables_and_unsupported_archives(filename, rejected):
    if rejected:
        with pytest.raises(ValidationError):
            FileValidator().validate_name(filename)
    else:
        FileValidator().validate_name(filename)


@pytest.mark.parametrize(
    ("archive_name", "build", "executable"),
    [
        ("bundle.zip", _zip_with, "evil.sh"),
        ("bundle.tar", _tar_with, "evil.bat"),
        ("bundle.zip", _zip_with, "evil.exe."),
    ],
)
def test_an_archive_is_refused_naming_only_its_executable_members(archive_name, build, executable):
    content = build([("ok.txt", b"safe"), (executable, b"@echo off")])

    with pytest.raises(ValidationError) as error:
        FileValidator().validate([SimpleUploadedFile(archive_name, content)])

    assert executable in str(error.value)
    assert "ok.txt" not in str(error.value)


def test_one_rejection_reports_every_offending_file():
    with pytest.raises(ValidationError) as error:
        FileValidator().validate(
            [SimpleUploadedFile("a.exe", b"MZ"), SimpleUploadedFile("b.rar", b"x")]
        )

    assert "a.exe" in str(error.value)
    assert ".rar" in str(error.value)


def test_unsupported_archive_with_trailing_dot_is_named_by_its_extension():
    with pytest.raises(ValidationError) as error:
        FileValidator().validate([SimpleUploadedFile("data.rar.", b"x")])

    assert "'.rar'" in str(error.value)


def test_rename_to_an_executable_name_with_trailing_dot_is_refused_naming_the_extension():
    serializer = StorageRenameSerializer(data={"from_path": "docs/a.txt", "to_path": "tool.exe."})

    assert not serializer.is_valid()
    assert "'.exe'" in str(serializer.errors["to_path"])


@pytest.mark.parametrize(
    ("sizes", "rejected"),
    [
        pytest.param([101], True, id="one-file-over-the-per-file-cap"),
        pytest.param([100], False, id="one-file-at-the-per-file-cap"),
        pytest.param([100, 100, 100, 100], True, id="batch-over-the-total-cap"),
        pytest.param([100, 100, 100], False, id="batch-at-the-total-cap"),
    ],
)
def test_size_caps_apply_per_file_and_per_batch(sizes, rejected):
    validator = _limited(max_file_bytes=100, max_total_bytes=300)
    files = [SimpleUploadedFile(f"f{index}.txt", b"x" * size) for index, size in enumerate(sizes)]

    if rejected:
        with pytest.raises(ValidationError):
            validator.validate(files)
    else:
        assert validator.validate(files) == files


def test_a_zip_with_too_many_entries_is_refused():
    validator = _limited(max_archive_entries=5)
    content = _zip_with([(f"f{index}.txt", b"tiny") for index in range(10)])

    with pytest.raises(ValidationError):
        validator.validate([SimpleUploadedFile("many.zip", content)])


def test_a_zip_declaring_more_than_the_expansion_cap_is_refused():
    validator = _limited(max_file_bytes=100_000, max_archive_uncompressed_bytes=1_000)
    content = _zip_with([("a.txt", b"x" * 2_000)], compression=zipfile.ZIP_STORED)

    with pytest.raises(ValidationError):
        validator.validate([SimpleUploadedFile("total.zip", content)])


def test_a_compressed_tar_inflating_past_the_cap_is_refused():
    """A tar.gz must be inflated through a hard cap before its headers are readable."""
    validator = _limited(max_file_bytes=10_000_000, max_archive_uncompressed_bytes=1_000)
    content = _tar_with([("zeros.bin", b"\0" * 500_000)], mode="w:gz")

    with pytest.raises(ValidationError):
        validator.validate([SimpleUploadedFile("big.tar.gz", content)])


def test_an_accepted_archive_is_left_readable_from_its_first_byte():
    validator = _limited(max_file_bytes=100_000)
    content = _zip_with([("readme.txt", b"hello"), ("data.csv", b"a,b,c")])
    upload = SimpleUploadedFile("bundle.zip", content)

    assert validator.validate([upload]) == [upload]
    assert upload.read() == content
