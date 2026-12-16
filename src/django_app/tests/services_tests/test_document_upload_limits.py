"""A knowledge document batch is capped in total size and container files are
inspected for their unpacked size at upload, not only at indexing."""

import zipfile
from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from tables.exceptions import DocumentUploadException
from tables.services.knowledge_services.document_management_service import (
    DocumentManagementService,
)


def _file(name: str, size: int) -> SimpleUploadedFile:
    return SimpleUploadedFile(name, b"x" * size)


def _zip_declaring(unpacked: int, name: str = "report.docx") -> SimpleUploadedFile:
    """A small ZIP (DOCX is one) whose single entry unpacks to `unpacked` bytes."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("word/document.xml", b"A" * unpacked)
    return SimpleUploadedFile(name, buffer.getvalue())


# `settings.MAX_UPLOAD_TOTAL_SIZE` is read once at startup, so the setting is overridden.
@override_settings(MAX_UPLOAD_TOTAL_SIZE=300)
def test_a_batch_of_individually_legal_files_over_the_total_cap_is_refused():
    with pytest.raises(DocumentUploadException):
        DocumentManagementService.validate_files_batch([_file(f"note{i}.txt", 150) for i in range(3)])


@override_settings(MAX_UPLOAD_TOTAL_SIZE=300)
def test_a_batch_within_the_total_cap_is_accepted():
    files = [_file(f"note{i}.txt", 150) for i in range(2)]

    assert len(DocumentManagementService.validate_files_batch(files)) == 2


@override_settings(MAX_ARCHIVE_UNCOMPRESSED_SIZE=100_000)
def test_a_docx_that_unpacks_past_the_archive_cap_is_refused():
    bomb = _zip_declaring(500_000)
    assert bomb.size < 10_000  # small on the wire, 50x that unpacked

    # A DocumentUploadException, not a DRF error that would escape the view as a 500.
    with pytest.raises(DocumentUploadException):
        DocumentManagementService.validate_files_batch([bomb])
