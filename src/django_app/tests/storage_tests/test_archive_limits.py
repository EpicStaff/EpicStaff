"""ArchiveExtractionGuard rejects a bomb without allocating it.

Entry and byte caps through extraction are pinned in test_archive_helpers; this file
pins only that the guarded reader stops within one chunk of the budget.
"""

from io import BytesIO

import pytest

from tables.services.storage_service.archive_unpacking.extraction_guard import (
    ArchiveExtractionGuard,
    ArchiveLimitExceeded,
    GuardedMemberReader,
)


def test_stops_reading_before_buffering_the_whole_oversized_member():
    guard = ArchiveExtractionGuard(max_entries=100, max_total_bytes=1_000)
    chunk = 64 * 1024
    reader = GuardedMemberReader(BytesIO(b"x" * 50_000_000), guard, "bomb.bin")

    with pytest.raises(ArchiveLimitExceeded):
        while reader.read(chunk):
            pass

    assert guard.bytes_read <= 1_000 + chunk
