from django.utils.dateparse import parse_datetime
from rbac.models import Organization
from tables.models import StorageFile
from tables.services.storage_service.base import AbstractStorageBackend
from tables.services.storage_service.db_sync import (
    StorageFileSync,
    _ancestor_paths,
    _name_of,
    _parent_of,
)
from tables.services.storage_service.path_utils import (
    TRASH_DIRECTORY,
    is_indexable_path,
    is_trash_path,
    storage_key,
)
from tables.validators.file_upload_validator import FileValidator
from utils.logger import logger

_SYNCED_FIELDS = ["name", "item_type", "size", "s3_modified", "parent_path"]
_BATCH_SIZE = 1000
_SKIPPED_SAMPLE_SIZE = 5


class StorageReconciler:
    """
    Reconciles StorageFile DB rows against the storage backend for a given org.

    Designed for one-time backfill at deploy and periodic drift recovery.
    Not used in the per-request read path — listing reads from DB directly.
    """

    def __init__(self, backend: AbstractStorageBackend):
        self._backend = backend

    def reconcile_file(
        self,
        org_id: int,
        path: str,
        *,
        sweep_stale_rows: bool = True,
        update_existing_rows: bool = True,
    ) -> None:
        """Make the org's live StorageFile row for the one object at `path` match the backend.

        `reconcile_tree` takes a folder: it lists `<prefix>/`, so given a file path it would
        see nothing and sweep that file's row as stale. A file is read directly instead. An
        executable is never indexed (and a live row for one is dropped), as in
        `reconcile_tree`. With `sweep_stale_rows=False` the row is only added or updated: a
        missing object or an executable leaves a row alone. With
        `update_existing_rows=False` a live row is left as it is, as in `reconcile_tree`.

        Raises:
            ValueError: `path` is inside the reserved recycle-bin folder.
        """
        if is_trash_path(path):
            raise ValueError(f"'{TRASH_DIRECTORY}' is not reconciled.")
        stored = self._backend.head_file(storage_key(org_id, path))
        if stored is not None and FileValidator().is_executable_filename(path):
            logger.warning("Not indexing executable object {} in org {}", path, org_id)
            stored = None
        if stored is None:
            if sweep_stale_rows:
                StorageFile.objects.filter(org_id=org_id, path=path).delete()
            return
        if (
            not update_existing_rows
            and StorageFile.objects.filter(org_id=org_id, path=path).exists()
        ):
            return
        StorageFileSync.on_upload(
            org_id, path, size=stored.size, s3_modified=parse_datetime(stored.modified)
        )

    def reconcile_tree(
        self,
        org_id: int,
        prefix: str = "",
        *,
        sweep_stale_rows: bool = True,
        update_existing_rows: bool = True,
    ) -> None:
        """Make the org's live StorageFile rows match the backend's objects under `prefix`.

        With `sweep_stale_rows=False` rows are only added and updated, never deleted: the
        listing is a snapshot, so a row for a file uploaded after it was taken would be
        mistaken for stale. A caller running concurrently with uploads (the end of a run)
        must use it; the price is that rows of objects deleted behind django's back stay
        until a full reconcile, overcounting the org's bytes.

        With `update_existing_rows=False` a live row is never changed, only rows for paths
        without one are created: a row the snapshot would update may already hold a newer
        size, written by a bucket notification or an upload after the listing was taken.

        Objects with a blocked executable extension are never indexed (and any live row
        for one is swept as stale); they are logged, not deleted, because deleting is
        the mutation handler's job. The same goes for a key no row can hold
        (`is_indexable_path`: a backslash, or a path too long for the row); one such key must
        not fail the whole batch of rows written with it.

        Recycle-bin rows are left alone: their objects live under the reserved
        trash folder, which is skipped here, so they are neither re-created as
        live files nor swept as stale.

        Raises:
            ValueError: `prefix` is inside the reserved recycle-bin folder.
        """
        if is_trash_path(prefix):
            raise ValueError(f"'{TRASH_DIRECTORY}' is not reconciled.")
        org = Organization.objects.get(id=org_id)
        org_prefix = f"org_{org_id}/"
        full_prefix = org_prefix + prefix

        raw_objects = self._backend.list_all_objects(full_prefix)

        file_validator = FileValidator()
        desired: dict[str, StorageFile] = {}
        ancestor_paths: set[str] = set()
        skipped_executables: list[str] = []
        skipped_unindexable: list[str] = []

        for key, size, modified_iso in raw_objects:
            if not key.startswith(org_prefix):
                continue
            rel_path = key[len(org_prefix) :]
            if is_trash_path(rel_path):
                continue
            if file_validator.is_executable_filename(rel_path):
                skipped_executables.append(rel_path)
                continue
            if not is_indexable_path(org_id, rel_path):
                skipped_unindexable.append(rel_path)
                continue

            desired[rel_path] = StorageFile(
                org=org,
                path=rel_path,
                name=_name_of(rel_path),
                item_type="file",
                size=size,
                s3_modified=parse_datetime(modified_iso),
                parent_path=_parent_of(rel_path),
            )
            ancestor_paths.update(_ancestor_paths(rel_path))

        if skipped_executables:
            logger.warning(
                "Not indexing {} executable object(s) in org {}, e.g. {}",
                len(skipped_executables),
                org_id,
                skipped_executables[:_SKIPPED_SAMPLE_SIZE],
            )
        if skipped_unindexable:
            logger.warning(
                "Not indexing {} object(s) in org {} whose path no index row can hold, e.g. {}",
                len(skipped_unindexable),
                org_id,
                skipped_unindexable[:_SKIPPED_SAMPLE_SIZE],
            )

        for folder_path in ancestor_paths:
            if folder_path not in desired:
                desired[folder_path] = StorageFile(
                    org=org,
                    path=folder_path,
                    name=_name_of(folder_path),
                    item_type="folder",
                    size=None,
                    s3_modified=None,
                    parent_path=_parent_of(folder_path),
                )

        # The unique (org, path) index only covers live rows, and an upsert
        # can't name a partial index as its conflict target, so this diffs
        # against the live rows instead.
        live_rows = StorageFile.objects.filter(org_id=org_id)
        if prefix:
            live_rows = live_rows.filter(path__startswith=prefix)
        existing = {row.path: row for row in live_rows.only("id", "path", *_SYNCED_FIELDS)}

        to_create = [row for path, row in desired.items() if path not in existing]
        to_update = []
        for path, wanted in desired.items() if update_existing_rows else ():
            row = existing.get(path)
            if row is not None and any(
                getattr(row, field) != getattr(wanted, field) for field in _SYNCED_FIELDS
            ):
                for field in _SYNCED_FIELDS:
                    setattr(row, field, getattr(wanted, field))
                to_update.append(row)
        stale_ids = [row.id for path, row in existing.items() if path not in desired]

        # ignore_conflicts: an upload landing between the read above and this
        # insert already made the live row. ON CONFLICT DO NOTHING (no target)
        # honors the partial unique index.
        StorageFile.objects.bulk_create(to_create, batch_size=_BATCH_SIZE, ignore_conflicts=True)
        # NOTE: never add created_by to _SYNCED_FIELDS: the update would erase authors.
        StorageFile.objects.bulk_update(to_update, _SYNCED_FIELDS, batch_size=_BATCH_SIZE)
        if not sweep_stale_rows:
            return
        for start in range(0, len(stale_ids), _BATCH_SIZE):
            StorageFile.objects.filter(id__in=stale_ids[start : start + _BATCH_SIZE]).delete()
