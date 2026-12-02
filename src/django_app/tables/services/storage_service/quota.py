from collections.abc import Mapping

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from rbac.models import Organization
from storage_credentials.resource_names import org_storage_prefix
from tables.exceptions import StorageQuotaExceeded
from tables.models import StorageFile
from tables.services.storage_service import get_storage_backend
from tables.services.storage_service.app_multipart_uploads import app_upload_ids
from tables.services.storage_service.dataclasses import BinPurgeGrant, PurgedBinEntry
from tables.services.storage_service.db_sync import StorageFileSync
from tables.services.storage_service.recycle_bin import StorageRecycleBinService


def _total_size(rows) -> int:
    return rows.aggregate(s=Sum("size"))["s"] or 0


def org_used_bytes(org_id: int) -> int:
    """How many bytes the org's files take, summed from StorageFile rows.

    Files in the recycle bin count too: their bytes are still stored, and
    leaving them out would let an org go past its quota by deleting and
    uploading again.
    """
    return _total_size(StorageFile.all_objects.filter(org_id=org_id))


def size_of_paths(org_id: int, paths) -> int:
    """Summed size of the org's files at these paths (0 for paths with no row)."""
    return _total_size(StorageFile.objects.filter(org_id=org_id, path__in=list(paths)))


def _shortfall(org_id: int, size: int, replacing=()) -> int:
    """Bytes missing for `size` more to fit; zero or less when they fit."""
    freed = size_of_paths(org_id, replacing) if replacing else 0
    return size - (settings.ORG_STORAGE_QUOTA - org_used_bytes(org_id) + freed)


def org_free_bytes(org_id: int, replacing=()) -> int:
    """Bytes the org may still upload; files at `replacing` count as freed."""
    return max(0, -_shortfall(org_id, 0, replacing))


def org_writable_bytes(org_id: int, replacing=(), *, bin_purge: BinPurgeGrant | None) -> int:
    """Bytes a write may add: the free bytes, plus what purging the org's storage bin frees
    when the write holds a `bin_purge` grant."""
    purgeable = StorageRecycleBinService.binned_bytes(org_id) if bin_purge is not None else 0
    return max(0, purgeable - _shortfall(org_id, 0, replacing))


def org_incomplete_upload_bytes(org_id: int) -> int:
    """Bytes the parts of the org's multipart uploads not yet completed take beyond what its
    StorageFile rows already count, whoever started them.

    An upload the app started (`app_multipart_uploads`) is counted per key: its parts less
    the size of the live row at that path, never below zero. The app writes that row from
    its own quota check before it completes the upload, and a replace keeps the old row
    until then, so counting both would refuse runs and revoke accounts for bytes already
    admitted. Every other upload counts in full, whatever row its key has: run code could
    otherwise park parts under the key of a file it wrote and leave them uncounted. When the
    app's uploads cannot be read, every upload counts in full.

    The uploads are listed before the app's records and the rows are read, so a row written
    in between is netted against its parts. An app upload completing in that window is
    counted in full for that one check: an overcount, never an undercount.

    Raises:
        StorageUnreachable: the store is down, timed out or failed on its side.
    """
    org_prefix = f"{org_storage_prefix(org_id)}/"
    uploads = get_storage_backend(organization_prefix="").incomplete_upload_parts(org_prefix)
    if not uploads:
        return 0
    app_uploads = app_upload_ids({upload.upload_id for upload in uploads})
    unnetted_bytes = 0
    app_part_bytes_by_path: dict[str, int] = {}
    for upload in uploads:
        if upload.upload_id not in app_uploads:
            unnetted_bytes += upload.part_bytes
            continue
        path = upload.key.removeprefix(org_prefix)
        app_part_bytes_by_path[path] = app_part_bytes_by_path.get(path, 0) + upload.part_bytes
    if not app_part_bytes_by_path:
        return unnetted_bytes
    live_row_sizes = dict(
        StorageFile.objects.filter(
            org_id=org_id, item_type="file", path__in=list(app_part_bytes_by_path)
        ).values_list("path", "size")
    )
    return unnetted_bytes + sum(
        max(0, part_bytes - (live_row_sizes.get(path) or 0))
        for path, part_bytes in app_part_bytes_by_path.items()
    )


def is_over_quota(org_id: int, incomplete_upload_bytes: int = 0) -> bool:
    """True when the org stores more than its quota: its StorageFile rows, plus the
    `incomplete_upload_bytes` given (`org_incomplete_upload_bytes`), which no row accounts
    for."""
    return org_used_bytes(org_id) + incomplete_upload_bytes > settings.ORG_STORAGE_QUOTA


def ensure_fits_quota(
    org_id: int, size: int, replacing=(), *, bin_purge: BinPurgeGrant | None
) -> None:
    """Raise 413 unless `size` more bytes fit, counting the storage bin as freeable under a
    `bin_purge` grant.

    An early reject only: record_files_within_quota decides, and purges, under the org lock.
    """
    if size > org_writable_bytes(org_id, replacing=replacing, bin_purge=bin_purge):
        raise StorageQuotaExceeded()


def record_files_within_quota(
    org_id: int,
    files: list[tuple[str, int]],
    folders=(),
    *,
    recycle_bin: StorageRecycleBinService,
    bin_purge: BinPurgeGrant | None,
    user: object | None = None,
    authors_by_path: Mapping[str, int | None] | None = None,
) -> list[PurgedBinEntry]:
    """Write rows for stored files [(path, size)] and empty folders, or raise 413 if they don't fit.

    The org row lock serializes the quota check across concurrent writers of one org.
    Under a `bin_purge` grant, files that don't fit first purge the org's oldest storage
    bin entries, just enough of them (see StorageRecycleBinService.make_room); if the whole
    bin isn't enough, nothing is purged. Without a grant they raise 413 straight away, the
    bin counted as used. `authors_by_path` overrides the author of the rows it names that get
    inserted; see `StorageFileSync.on_bulk_upload`.

    Returns:
        The bin entries purged, oldest first; empty when the files fit as they were.

    Raises:
        StorageQuotaExceeded: the files don't fit, even with the storage bin purged when
            the write may purge it.
    """
    size = sum(file_size for _, file_size in files)
    replacing = [path for path, _ in files]
    with transaction.atomic():
        Organization.objects.select_for_update().get(pk=org_id)
        purged = []
        shortfall = _shortfall(org_id, size, replacing)
        if shortfall > 0:
            if bin_purge is None:
                raise StorageQuotaExceeded()
            purged = recycle_bin.make_room(org_id, shortfall, actor=bin_purge.actor)
            # make_room skips an entry another purge removed after the pick, and an agent
            # write adds bytes without taking the org lock, so what make_room freed may
            # still fall short: this locked re-check is what decides.
            if _shortfall(org_id, size, replacing) > 0:
                raise StorageQuotaExceeded()
        StorageFileSync.on_bulk_upload(
            org_id, files, folders, user=user, authors_by_path=authors_by_path
        )
    return purged
