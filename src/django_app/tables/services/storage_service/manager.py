import mimetypes
import re
import uuid
import zipfile
from collections.abc import Iterator, Mapping

from django.conf import settings
from django.db import transaction
from django.db.models import Case, F, IntegerField, Q, QuerySet, Sum, Value, When
from django.db.models.functions import Lower
from django.utils.dateparse import parse_datetime
from rbac.authorship import org_member_ids, represent_authorship_time
from rbac.models import Organization
from rbac.models.enums import Permission
from src.shared.epicstaff_storage.path_safety import sanitize_storage_path
from src.shared.models import UserAction
from tables.models import StorageFile
from tables.services.storage_service.access import _SEEN_IN_FULL, StoragePathAccess, _Appearance
from tables.services.storage_service.base import (
    READ_CHUNK_SIZE,
    AbstractStorageBackend,
    SourceCleanupError,
)
from tables.services.storage_service.dataclasses import (
    BinPurgeGrant,
    FileDownload,
    FileInfo,
    FileListItem,
    FolderInfo,
    ObjectStream,
    PurgedBinEntry,
    TreeNode,
)
from tables.services.storage_service.db_sync import StorageFileSync
from tables.services.storage_service.path_utils import (
    check_new_name,
    check_path_length,
    storage_key,
    trash_batch_prefix,
    trash_storage_key,
)
from tables.services.storage_service.quota import (
    ensure_fits_quota,
    record_files_within_quota,
)
from tables.services.storage_service.recycle_bin import StorageRecycleBinService
from user_audit.recorder import record_user_action
from utils.logger import logger

# A search counts its matches up to here; past it the total says "more than this".
_SEARCH_COUNT_CAP = 1000


class _ZipStreamSink:
    """Write-only, non-seekable target for ZipFile that hands written bytes back to the caller.

    Having no tell/seek makes zipfile switch to data descriptors, so entries are
    written strictly forward and nothing has to be rewound.
    """

    def __init__(self) -> None:
        self._pending: list[bytes] = []

    def write(self, data: bytes) -> int:
        self._pending.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def drain(self) -> list[bytes]:
        """Return the non-empty bytes written since the last drain and forget them."""
        pending = b"".join(self._pending)
        self._pending.clear()
        return [pending] if pending else []


# Digits capped: int() refuses strings past 4300 digits, which would surface as a 500.
_BYTE_RANGE = re.compile(r"bytes=(\d{1,18})-(\d{0,18})")


def _parse_byte_range(header: str | None) -> tuple[int, int | None] | None:
    """Parse a single "bytes=first-[last]" Range into (first, last); None = send the whole file."""
    match = _BYTE_RANGE.fullmatch(header.strip()) if header else None
    if not match:
        return None
    first = int(match[1])
    last = int(match[2]) if match[2] else None
    if last is not None and last < first:
        return None
    return first, last


def _path_within(entry_path: str, path: str) -> str:
    """Return `path` relative to the entry at `entry_path`: "" for the entry itself.

    A folder's own row ("docs/") and a file's row ("docs/a.txt" moved as itself) are "";
    rows beneath a folder keep their relative path ("a.txt", "sub/").
    """
    if path.rstrip("/") == entry_path:
        return ""
    return path[len(entry_path) + 1 :] if entry_path else path


def _authors_at_destination(
    destination_folder: str,
    copied_paths: list[str],
    authors_by_path_within: Mapping[str, int | None],
) -> dict[str, int | None]:
    """Translate authors keyed by path within a copied entry to its destination paths.

    The backend copies the entry into `destination_folder` under a possibly deduplicated
    name, so every copied path is `<destination_folder>/<entry name>[/<path within>]`.
    A copied path whose source had no row gets no author. A folder entry also maps
    source rows the backend reported no object for (folders with no marker), so they
    are not mistaken for new ancestor folders.
    """
    prefix = f"{destination_folder.rstrip('/')}/" if destination_folder.strip("/") else ""
    authors: dict[str, int | None] = {}
    folder_base = None
    for path in copied_paths:
        entry_name, separator, path_within = path[len(prefix) :].partition("/")
        authors[path] = authors_by_path_within.get(path_within)
        if separator:
            folder_base = f"{prefix}{entry_name}/"
    if folder_base is not None:
        for path_within, author_id in authors_by_path_within.items():
            authors.setdefault(f"{folder_base}{path_within}", author_id)
    return authors


def _copied_entry_path(destination_folder: str, copied_paths: list[str]) -> str | None:
    """The path the copied entry itself got, `<destination_folder>/<entry name>`, ending in
    "/" for a folder; None when the copy created nothing.

    The same layout `_authors_at_destination` reads: the backend may have deduplicated the
    entry's name, so it is read from a copied path, not from the source.
    """
    prefix = f"{destination_folder.rstrip('/')}/" if destination_folder.strip("/") else ""
    for path in copied_paths:
        entry_name, separator, _ = path[len(prefix) :].partition("/")
        return f"{prefix}{entry_name}{separator}"
    return None


def _stored_source_path(source_path: str, entry_path: str | None) -> str:
    """`source_path` in the form its rows were stored: a folder's path ends in "/"."""
    is_folder = entry_path is not None and entry_path.endswith("/")
    return source_path.rstrip("/") + ("/" if is_folder else "")


def _key_in_form_of(path: str, key: str) -> str:
    """`key`, ending with "/" when `path` names a folder.

    A backend reads a key ending with "/" as the folder alone, so an operation on the
    folder "x/" never touches the object of a file "x" stored next to it. A path
    without the "/" names the file, else the folder, as before.
    """
    return key + "/" if path.endswith("/") and not key.endswith("/") else key


def _with_last_edit(rows: QuerySet[StorageFile]) -> QuerySet[StorageFile]:
    """Annotate each row with its last editor id and edit time, read in the same query."""
    return rows.annotate(
        last_editor_id=F("last_edits__edited_by"), last_edit_time=F("last_edits__edited_at")
    )


def _authorship_of(row: StorageFile) -> dict:
    """Return the author and last-edit fields of a row loaded through `_with_last_edit`.

    User fields are ids; the API layer replaces them with user summaries.
    """
    return {
        "created_by": row.created_by_id,
        "created_at": represent_authorship_time(row.created_at),
        "last_edited_by": row.last_editor_id,
        "last_edited_at": represent_authorship_time(row.last_edit_time),
    }


# Tree nodes without a row of their own (the requested root, folders implied by a deeper
# path) have no author or editor.
_NO_AUTHORSHIP = {
    "created_by": None,
    "created_at": None,
    "last_edited_by": None,
    "last_edited_at": None,
}


def _marks(appearance: _Appearance) -> dict:
    return {"limited": appearance.limited, "upload_only": appearance.upload_only}


def _folder_seen_by_name(
    name: str, appearance: _Appearance, entity_actions_allowed: list[str]
) -> FileListItem:
    """A folder the caller cannot view: its name and how it shows, none of its details.

    One the caller passes through leads to something they can view; a drop box shows them
    nothing inside.
    """
    return FileListItem(
        id=None,
        name=name,
        type="folder",
        size=0,
        modified=None,
        is_empty=not appearance.limited,
        limited=appearance.limited,
        upload_only=appearance.upload_only,
        entity_actions_allowed=entity_actions_allowed,
    )


class StorageManager:
    """
    Org-aware wrapper around AbstractStorageBackend.

    The backend must be initialized with organization_prefix="" so that path
    composition stays here, not inside the backend. This lets cross-org
    operations work naturally — source and destination keys can belong to
    different orgs without any backend changes.

    Authorization is enforced at the API layer (StorageAPIView:
    IsAuthenticated + HasOrgPermission(FILES) + active-org membership, and
    superadmin-only for cross-org transfers). This manager only composes
    org-scoped keys and delegates to the backend; a method that takes a
    `StoragePathAccess` shows, packs or copies only what that access allows.

    Mutating methods take the acting `user`, which authors the rows they create
    (see StorageFileSync); system callers omit it.
    """

    def __init__(self, backend: AbstractStorageBackend):
        self._backend = backend

    # --- Path helpers ---

    @staticmethod
    def organization_prefix(org_id: int) -> str:
        """Return the storage key prefix under which every object of an organization lives."""
        return storage_key(org_id, "")

    def _build_storage_key(self, org_id: int, relative_path: str) -> str:
        """Return the full storage key for a relative path inside an org."""
        return storage_key(org_id, relative_path)

    def _entry_key(self, org_id: int, path: str) -> str:
        """Return the key of the file or folder an operation acts on; see `_key_in_form_of`."""
        return _key_in_form_of(path, self._build_storage_key(org_id, path))

    @staticmethod
    def _trash_entry_key(org_id: int, batch: uuid.UUID, trashed_path: str) -> str:
        return _key_in_form_of(trashed_path, trash_storage_key(org_id, batch, trashed_path))

    def _strip_org_prefix(self, org_id: int, full_key: str) -> str:
        """Convert a full storage key back to a relative path by removing the org prefix."""
        return full_key.removeprefix(self.organization_prefix(org_id))

    @staticmethod
    def _validate_new_entry_path(org_id: int, path: str, *, is_folder: bool) -> None:
        """Reject a path no new file or folder may be created at."""
        check_new_name(path)
        check_path_length(org_id, path, is_folder=is_folder)

    @staticmethod
    def _source_is_folder(org_id: int, source_path: str) -> bool:
        return StorageFile.objects.filter(
            org_id=org_id, path=source_path.rstrip("/") + "/", item_type="folder"
        ).exists()

    @staticmethod
    def _transferred_entry_path(source_path: str, destination_path: str) -> str:
        """Path the moved or copied entry itself takes inside the destination folder."""
        source_name = source_path.rstrip("/").rsplit("/", 1)[-1]
        destination_folder = destination_path.strip("/")
        return f"{destination_folder}/{source_name}" if destination_folder else source_name

    @staticmethod
    def _refuse_destination_inside_source(source_path: str, destination_path: str) -> None:
        """Refuse a move whose destination is the source or lies under it: the backend
        copies the entries, then deletes the source prefix, copies included."""
        source_clean = source_path.strip("/")
        destination_clean = destination_path.strip("/")
        if destination_clean == source_clean or destination_clean.startswith(source_clean + "/"):
            raise ValueError("Cannot move an entry into itself or one of its subfolders.")

    def _validate_transfer(
        self, src_org_id: int, source_path: str, dst_org_id: int, destination_path: str
    ) -> None:
        """Reject a move or copy whose destination neither storage nor the index can hold."""
        if destination_path.strip("/"):
            self._validate_new_entry_path(dst_org_id, destination_path, is_folder=True)

        transferred_entry_path = self._transferred_entry_path(source_path, destination_path)
        check_new_name(transferred_entry_path)
        check_path_length(
            dst_org_id,
            transferred_entry_path,
            is_folder=self._source_is_folder(src_org_id, source_path),
        )

    # --- Single-org operations ---

    def list_(
        self, org_id: int, prefix: str = "", *, access: StoragePathAccess
    ) -> list[FileListItem]:
        """List the files and folders directly in `prefix`, folders first.

        Only what the caller sees there (`StoragePathAccess.appearance`); a folder they see
        by name only comes without its details, and `is_empty` counts only what a
        listing of the folder would show them.
        """
        norm = (prefix.rstrip("/") + "/") if prefix else ""
        rows = list(
            _with_last_edit(StorageFile.objects.filter(org_id=org_id, parent_path=norm)).order_by(
                Case(
                    When(item_type="folder", then=Value(0)),
                    default=Value(1),
                    output_field=IntegerField(),
                ),
                Lower("name"),
            )
        )
        listed = [
            (row, appearance) for row in rows if (appearance := access.appearance(row.path)).shown
        ]

        non_empty = self._non_empty_folders(
            org_id,
            [
                row.path
                for row, appearance in listed
                if row.item_type == "folder" and appearance.viewable
            ],
            access,
        )

        items = []
        for row, appearance in listed:
            entity_actions_allowed = access._actions_allowed_at(row.path)
            if not appearance.viewable:
                items.append(_folder_seen_by_name(row.name, appearance, entity_actions_allowed))
            elif row.item_type == "folder":
                items.append(
                    FileListItem(
                        id=row.id,
                        name=row.name,
                        type="folder",
                        size=row.size or 0,
                        modified=row.s3_modified.isoformat() if row.s3_modified else None,
                        is_empty=row.path not in non_empty,
                        entity_actions_allowed=entity_actions_allowed,
                        **_authorship_of(row),
                    )
                )
            else:
                items.append(
                    FileListItem(
                        id=row.id,
                        name=row.name,
                        type="file",
                        size=row.size or 0,
                        modified=row.s3_modified.isoformat() if row.s3_modified else None,
                        is_empty=False,
                        entity_actions_allowed=entity_actions_allowed,
                        **_authorship_of(row),
                    )
                )

        return items

    @staticmethod
    def _non_empty_folders(
        org_id: int, folder_paths: list[str], access: StoragePathAccess
    ) -> set[str]:
        """Return the folders among `folder_paths` a listing would show something in.

        `access` is asked of folders the caller can view only.
        """
        if not folder_paths:
            return set()
        children = StorageFile.objects.filter(org_id=org_id, parent_path__in=folder_paths)
        return {
            parent_path
            for parent_path, path in children.values_list("parent_path", "path")
            if access.appearance(path).shown
        }

    def _existing_file_key(self, org_id: int, path: str) -> str:
        """Storage key of the file at `path`; a path ending with "/" names a folder, never a file.

        Raises:
            FileNotFoundError: No file is stored at `path`.
        """
        # As access checks read it: the file "reports" is not reached through "reports/".
        file_exists = (
            not path.endswith("/")
            and StorageFile.objects.filter(org_id=org_id, path=path, item_type="file").exists()
        )
        if not file_exists:
            raise FileNotFoundError(f"File does not exist: {path}")
        return self._build_storage_key(org_id, path)

    def download(self, org_id: int, path: str) -> FileDownload:
        """Read the whole file into memory; for server-side consumers, not client downloads."""
        return FileDownload(self._backend.download(self._existing_file_key(org_id, path)))

    def open_download(
        self, org_id: int, path: str, range_header: str | None = None
    ) -> ObjectStream:
        """Open a file for streaming to a client, honoring a single-range Range header.

        An unparsable Range header streams the whole file.

        Raises:
            FileNotFoundError: The org has no such file.
            RangeNotSatisfiable: The range starts past the end of the file.
        """
        key = self._existing_file_key(org_id, path)
        # Offsets come from the object, not StorageFile.size: agent writes can skip the row.
        byte_range = _parse_byte_range(range_header)
        if byte_range is None:
            return self._backend.open_object(key)
        return self._backend.open_object(key, *byte_range)

    def delete(self, org_id: int, path: str, *, user: object | None) -> uuid.UUID | None:
        """Move a file, or a folder with everything under it, to the recycle bin.

        `user` is recorded as who deleted it.

        The rows are binned first and the objects moved second, inside one
        transaction. If copying to the trash fails, the rows stay live and the
        partial trash copies are removed. If only deleting the originals fails,
        every object is already in the trash, so the rows stay binned and the
        leftover originals get one more delete. Returns the batch, or None when
        nothing live sits at `path` (unindexed objects there are left alone).

        Raises:
            ValueError: the path is unsafe or inside the reserved recycle-bin folder.
        """
        live_key = self._entry_key(org_id, path)  # validates before any DB work
        with transaction.atomic():
            # The org row lock restores and uploads take, first as they do: a delete
            # runs alone among them, so a restore can't move a folder back into a
            # subtree this delete is binning, nor an upload land in it meanwhile.
            Organization.objects.select_for_update().get(pk=org_id)
            subtree = StorageFileSync.on_soft_delete(org_id, path, user=user)
            if subtree is None:
                return None
            trash_key = self._trash_entry_key(org_id, subtree.batch, subtree.root_path)
            try:
                self._backend.rename(live_key, trash_key)
            except FileNotFoundError:
                # A folder made only by an upload's ancestors has no marker,
                # and index drift can leave a row without an object.
                logger.warning("Storage key {} has no objects; only its rows were binned", live_key)
            except SourceCleanupError as error:
                # Every object reached the trash, and some sources may already be
                # gone: the trash is now the copy that counts, so the rows stay
                # binned. The leftover sources are duplicates.
                self._delete_leftover_sources(error.source_keys)
            except Exception:
                # The copy failed, so no source was deleted yet: the live
                # objects are intact. Drop the partial trash copies.
                self._discard_trash_batch(org_id, subtree.batch)
                raise
        return subtree.batch

    def _delete_leftover_sources(self, source_keys: list[str]) -> None:
        try:
            self._backend.delete_keys(source_keys)
        except Exception:
            # Left in place, the reconciler would index them as live files again.
            logger.exception(
                "Could not delete {count} leftover source objects (first: {first}); "
                "they are duplicates of objects already moved",
                count=len(source_keys),
                first=source_keys[:5],
            )

    def move_from_trash(
        self, org_id: int, batch: uuid.UUID, trashed_path: str, destination_path: str
    ) -> None:
        """Move a binned file or folder's objects from its trash batch back to a live path.

        A folder made only by an upload's ancestors has no objects; that's fine.
        Paths in folder form ("a/") act on the folder alone, so a batch holding both
        a file "a" and a folder "a/" (storage allows it) moves each on its own.

        Raises:
            FileExistsError: an object already sits at the destination.
        """
        destination_key = self._entry_key(org_id, destination_path)
        try:
            self._backend.rename(
                self._trash_entry_key(org_id, batch, trashed_path), destination_key
            )
        except FileExistsError:
            raise  # checked before anything was copied: the destination isn't ours
        except FileNotFoundError:
            logger.warning("Trash path {} of batch {} has no objects", trashed_path, batch)
        except SourceCleanupError as error:
            # Every object reached the live path; the trash copies left are duplicates.
            self._delete_leftover_sources(error.source_keys)
        except Exception:
            # The copy failed partway. rename checked the destination was free
            # first, so whatever sits there now is a partial copy of ours: left
            # behind it would block every retry and be indexed as live files.
            self._discard_partial_copy(destination_key)
            raise

    def _discard_partial_copy(self, destination_key: str) -> None:
        try:
            # A folder key deletes everything under the folder, a file key the file.
            self._backend.delete(destination_key)
        except Exception:
            logger.exception("Could not remove the partial restore copy at {}", destination_key)

    def delete_trash_path(self, org_id: int, batch: uuid.UUID, trashed_path: str) -> None:
        """Delete a binned file's objects, or a binned folder's, from its trash batch."""
        # A folder key deletes everything under the folder, a file key the file.
        self._backend.delete(self._trash_entry_key(org_id, batch, trashed_path))

    def delete_trash_batch(self, org_id: int, batch: uuid.UUID) -> None:
        """Delete every object of a trash batch."""
        self._backend.delete_prefix(trash_batch_prefix(org_id, batch))

    def _discard_trash_batch(self, org_id: int, batch: uuid.UUID) -> None:
        try:
            self._backend.delete_prefix(trash_batch_prefix(org_id, batch))
        except Exception:
            logger.exception(
                "Could not remove the partial trash copies of batch {batch} in org {org_id}",
                batch=batch,
                org_id=org_id,
            )

    def mkdir(self, org_id: int, path: str, *, user: object | None = None) -> None:
        self._validate_new_entry_path(org_id, path, is_folder=True)
        self._backend.mkdir(self._build_storage_key(org_id, path))
        StorageFileSync.on_mkdir(org_id, path, user=user)

    def move(
        self,
        org_id: int,
        source_path: str,
        destination_path: str,
        *,
        user: object | None = None,
    ) -> None:
        """Move a file or folder into the destination folder, under a deduplicated name."""
        self._refuse_destination_inside_source(source_path, destination_path)
        self._validate_transfer(org_id, source_path, org_id, destination_path)
        actual_key = self._backend.move(
            self._entry_key(org_id, source_path),
            self._build_storage_key(org_id, destination_path),
        )
        actual_path = self._strip_org_prefix(org_id, actual_key)
        StorageFileSync.on_move(org_id, source_path, actual_path, user=user)

    def rename(
        self,
        org_id: int,
        source_path: str,
        destination_path: str,
        *,
        user: object | None = None,
    ) -> None:
        """Move a file or folder to the exact destination path."""
        self._refuse_destination_inside_source(source_path, destination_path)
        # Drifts the same way delete already tolerates: a missing source row reads as a file.
        source_is_folder = self._source_is_folder(org_id, source_path)
        self._validate_new_entry_path(org_id, destination_path, is_folder=source_is_folder)

        destination_clean = destination_path.rstrip("/")
        destination_exists = StorageFile.objects.filter(
            org_id=org_id, path__in=[destination_clean, destination_clean + "/"]
        ).exists()
        if destination_exists:
            raise FileExistsError(f"Destination already exists: {destination_path}")

        try:
            self._backend.rename(
                self._entry_key(org_id, source_path),
                self._build_storage_key(org_id, destination_path),
            )
        except SourceCleanupError as error:
            # Every object reached the destination: record the move, and the
            # sources left behind are duplicates.
            self._delete_leftover_sources(error.source_keys)
        # rename never dedupes — the guard above confirmed this exact path was
        # free, so destination_path IS the actual path (unlike move).
        StorageFileSync.on_move(org_id, source_path, destination_path, user=user)

    def copy(
        self,
        org_id: int,
        source_path: str,
        destination_path: str,
        *,
        user: object | None = None,
        bin_purge: BinPurgeGrant | None = None,
        access: StoragePathAccess,
    ) -> list[PurgedBinEntry]:
        """Copy within the org's quota; returns the bin entries purged to make room.
        Only a `bin_purge` grant lets the copy purge the org's storage bin to fit.
        The new copy is recorded as a user action, the source's path as its previous name
        (see `StorageFileSync.record_transfer`).
        A folder is copied with only what `access` may View inside it."""
        purged, entry_path = self._copy_within_quota(
            org_id,
            source_path,
            org_id,
            destination_path,
            user=user,
            bin_purge=bin_purge,
            only=self._viewable_inside(org_id, source_path, access),
        )
        StorageFileSync.record_transfer(
            UserAction.COPIED,
            org_id,
            entry_path,
            source_path=_stored_source_path(source_path, entry_path),
            user=user,
        )
        return purged

    def _copy_within_quota(
        self,
        src_org_id: int,
        source_path: str,
        dst_org_id: int,
        destination_path: str,
        *,
        user: object | None = None,
        authors_by_path_within: Mapping[str, int | None] | None = None,
        bin_purge: BinPurgeGrant | None = None,
        only: frozenset[str] | None = None,
    ) -> tuple[list[PurgedBinEntry], str | None]:
        """Copy source into the destination folder and record the copies within its org's quota.
        Over quota the copies are deleted again; the org lock is never held across the S3 copy.
        Returns the destination org's bin entries purged to make room, which only a
        `bin_purge` grant allows (see record_files_within_quota), and the path the copied
        entry got (see `_copied_entry_path`).

        The copies are authored by `user` unless `authors_by_path_within` is given: it maps
        each source row's path within the copied entry ("" for the entry itself, see
        `_path_within`) to the author its copy gets, and a copy it does not name gets no
        author. Ancestor folders the copy creates are still authored by `user`.

        `only` names, relative to a source folder, the paths to copy; None copies it whole
        (see `AbstractStorageBackend.copy`).

        Known limitation: only the copied entry's own path is length-checked at the
        destination; a deep descendant's composed path can still overflow StorageFile.path.
        """
        self._validate_transfer(src_org_id, source_path, dst_org_id, destination_path)

        # Early reject only: rows of files that predate size tracking count as 0 here.
        ensure_fits_quota(
            dst_org_id, self._recorded_size(src_org_id, source_path), bin_purge=bin_purge
        )

        copied = self._backend.copy(
            self._entry_key(src_org_id, source_path),
            self._build_storage_key(dst_org_id, destination_path),
            only=only,
        )

        files, folders = [], []
        for key, size in copied:
            path = self._strip_org_prefix(dst_org_id, key)
            if key.endswith("/"):
                folders.append(path)
            else:
                files.append((path, size))

        destination_folder = self._strip_org_prefix(
            dst_org_id, self._build_storage_key(dst_org_id, destination_path)
        )
        copied_paths = [*(path for path, _ in files), *folders]
        authors_by_path = None
        if authors_by_path_within is not None:
            authors_by_path = _authors_at_destination(
                destination_folder, copied_paths, authors_by_path_within
            )

        try:
            purged = record_files_within_quota(
                dst_org_id,
                files,
                folders,
                recycle_bin=StorageRecycleBinService(self),
                bin_purge=bin_purge,
                user=user,
                authors_by_path=authors_by_path,
            )
        except BaseException:
            self._backend.discard_keys([key for key, _ in copied])
            raise
        return purged, _copied_entry_path(destination_folder, copied_paths)

    @staticmethod
    def _kept_authors_by_path_within(
        src_org_id: int, source_path: str, dst_org_id: int
    ) -> dict[str, int | None]:
        """Map each source row's path within the moved entry to the author it keeps.

        An author is kept only while a member of the destination org. Two queries,
        whatever the number of rows.
        """
        source = sanitize_storage_path(source_path, allow_empty=True, allow_leading_slash=True)
        source = source.rstrip("/")
        rows = list(
            StorageFile.objects.filter(org_id=src_org_id)
            .filter(Q(path=source) | Q(path__startswith=f"{source}/" if source else ""))
            .values_list("path", "created_by_id")
        )
        # NOTE: membership is read before the copy, so a user removed from the destination
        # org while the copy runs can still land as author. Accepted: the window is tiny.
        kept_author_ids = org_member_ids(
            org_id=dst_org_id, user_ids={author_id for _, author_id in rows}
        )
        return {
            _path_within(source, path): (author_id if author_id in kept_author_ids else None)
            for path, author_id in rows
        }

    @staticmethod
    def _viewable_inside(
        org_id: int, source_path: str, access: StoragePathAccess
    ) -> frozenset[str] | None:
        """Return, relative to the source folder, the paths of what the caller may View in it.

        None when everything may be copied: a file, or a folder the caller may View
        whole. Only stored items count, so an object without a row in a
        partly viewable folder stays behind.
        """
        folder = source_path.rstrip("/") + "/"
        paths = list(
            StorageFile.objects.filter(org_id=org_id, path__startswith=folder).values_list(
                "path", flat=True
            )
        )
        viewable = [path for path in paths if access.holds(path, Permission.READ)]
        if len(viewable) == len(paths):
            return None
        return frozenset(path[len(folder) :] for path in viewable)

    @staticmethod
    def _recorded_size(org_id: int, source_path: str) -> int:
        """Sum of the source's file row sizes; a missing size counts as 0."""
        source = sanitize_storage_path(source_path, allow_empty=True, allow_leading_slash=True)
        rows = StorageFile.objects.filter(org_id=org_id, item_type="file").filter(
            Q(path=source) | Q(path__startswith=source + "/")
        )
        return rows.aggregate(total=Sum("size"))["total"] or 0

    def record_external_write(self, org_id: int, path: str) -> None:
        """Record a file an agent or sandbox already wrote, at its stored size; no quota check."""
        stored = self._backend.head_file(self._build_storage_key(org_id, path))
        if stored is None:
            raise FileNotFoundError(f"No file at {path}")
        StorageFileSync.on_upload(
            org_id, path, size=stored.size, s3_modified=parse_datetime(stored.modified)
        )

    def record_external_delete(self, org_id: int, path: str) -> bool:
        """Drop the index rows of a path an agent or sandbox reports deleted, if storage agrees.

        The report comes from code that can forge it, so it is only a hint: rows go
        only when no object is left at the path or anywhere under it (files, `.keep`
        and folder markers all count).

        Returns:
            True if the rows were dropped, False if something still exists there.

        Raises:
            Exception: The store could not be asked; the rows are left as they are.
        """
        key = self._build_storage_key(org_id, path.rstrip("/"))
        still_stored = self._backend.head_file(key) is not None or self._backend.has_any_key(
            key + "/"
        )
        if still_stored:
            return False
        StorageFileSync.on_delete(org_id, path)
        return True

    def info(self, org_id: int, path: str) -> FileInfo | FolderInfo:
        """Return the file at `path`, else the folder; a path ending with "/" names the folder only."""
        clean_path = path.rstrip("/")
        org_rows = _with_last_edit(StorageFile.objects.filter(org_id=org_id))
        file_row = None if path.endswith("/") else org_rows.filter(path=clean_path).first()
        if file_row is not None:
            content_type, _ = mimetypes.guess_type(file_row.name)
            return FileInfo(
                id=file_row.id,
                name=file_row.name,
                path=file_row.path,
                size=file_row.size or 0,
                content_type=content_type or "application/octet-stream",
                modified=(file_row.s3_modified or file_row.created_at).isoformat(),
                **_authorship_of(file_row),
            )

        folder_path = clean_path + "/"
        try:
            row = org_rows.get(path=folder_path)
            return FolderInfo(
                id=row.id,
                name=row.name,
                path=row.path,
                modified=(row.s3_modified or row.created_at).isoformat(),
                **_authorship_of(row),
            )
        except StorageFile.DoesNotExist:
            pass

        raise FileNotFoundError(f"File does not exist: {path}")

    def object_size(self, org_id: int, path: str) -> int:
        """Return a file's byte size as the object store reports it.

        Unlike ``info``, this asks the backend rather than the index, for rows
        whose ``size`` was never recorded (e.g. rows created by ``on_copy``).

        Raises:
            FileNotFoundError: No file object exists at ``path``.
        """
        object_info = self._backend.info(self._build_storage_key(org_id, path))
        if not isinstance(object_info, FileInfo):
            raise FileNotFoundError(f"File does not exist: {path}")
        return object_info.size

    def exists(self, org_id: int, path: str) -> bool:
        return self._backend.exists(self._entry_key(org_id, path))

    def download_zip(
        self, org_id: int, paths: list[str], *, access: StoragePathAccess
    ) -> tuple[str, Iterator[bytes], list[StorageFile]]:
        """
        Resolve the zip filename and archive entries eagerly (DB-first), then
        return the resolved filename alongside a generator that streams the
        archive bytes, and the files left out.

        Naming rule:
          - Single folder: zip named "<folder name>.zip"; entries are
            relative to the folder (folder contents sit at the zip root, no
            wrapper directory).
          - Single file: zip named "<file name>.zip"; entry is the bare file
            name.
          - Multiple paths: zip named "download.zip"; entries keep their
            full org-relative path.

        A path names the file there, else the folder (`StoragePathAccess.items`); one the
        caller cannot view is missing. Only the files they may Export are packed. The
        files left out are the ones they can view; what they cannot view is neither
        packed nor named. A zip of one file needs Export on it, as its download does.

        Raises:
            FileNotFoundError: Nothing the caller can view is stored at a path.
            EntityPermissionDeniedError: The one file asked for lacks Export.
        """
        unique_paths = list(dict.fromkeys(paths))
        single_path = len(unique_paths) == 1
        entries: list[tuple[str, str]] = []  # (storage_path, arcname)
        skipped: list[StorageFile] = []
        seen_storage_paths: set[str] = set()
        resolved_row = None

        def add_entry(storage_path: str, arcname: str) -> None:
            # A file reached twice (repeated path, or inside another selected
            # folder) is archived once.
            if storage_path in seen_storage_paths:
                return
            if len(entries) >= settings.MAX_ARCHIVE_ENTRIES:
                raise ValueError(f"The download has more than {settings.MAX_ARCHIVE_ENTRIES} files")
            seen_storage_paths.add(storage_path)
            entries.append((storage_path, arcname))

        def pack(file_row: StorageFile, arcname: str) -> None:
            if access.appearance(file_row.path).viewable:
                if access.holds(file_row.path, Permission.EXPORT):
                    add_entry(file_row.path, arcname)
                else:
                    skipped.append(file_row)

        found = access.items(unique_paths, Permission.READ)
        for path in unique_paths:
            row = found.get(path)
            if row is None:
                raise FileNotFoundError(f"Path does not exist: {path}")
            if single_path and row.item_type != "folder":
                access.items([path], Permission.EXPORT)

            resolved_row = row

            if row.item_type == "folder":
                file_rows = StorageFile.objects.filter(
                    org_id=org_id, path__startswith=row.path, item_type="file"
                ).order_by("path")
                for file_row in file_rows.iterator():
                    arcname = (
                        file_row.path[len(row.path) :] if single_path else file_row.path.lstrip("/")
                    )
                    pack(file_row, arcname)
            else:
                pack(row, row.name if single_path else row.path.lstrip("/"))

        zip_filename = f"{resolved_row.name}.zip" if single_path else "download.zip"
        return zip_filename, self._stream_zip(org_id, entries), skipped

    def _stream_zip(self, org_id: int, entries: list[tuple[str, str]]) -> Iterator[bytes]:
        """Stream a zip of resolved (storage_path, arcname) entries without buffering it whole.

        Each file is read from the backend in chunks and compressed straight into
        the output, so memory stays bounded by the chunk size, not the archive size.
        """
        sink = _ZipStreamSink()
        with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED) as archive:
            for storage_path, arcname in entries:
                key = self._build_storage_key(org_id, storage_path)
                with archive.open(arcname, "w", force_zip64=True) as entry:
                    for chunk in self._backend.iter_object(key, READ_CHUNK_SIZE):
                        entry.write(chunk)
                        yield from sink.drain()
        yield from sink.drain()

    def list_tree(
        self,
        org_id: int,
        prefix: str = "",
        max_depth: int | None = None,
        max_entries: int = 50_000,
        *,
        access: StoragePathAccess,
    ) -> tuple[TreeNode, bool]:
        """Return the tree of everything below `prefix`, and whether it was cut at `max_entries`.

        The tree holds only what `access` sees, as `list_` does for each
        folder: folders they only pass through on the way to a viewable item are marked
        limited and drop boxes upload only, both without their details.
        """
        norm = (prefix.rstrip("/") + "/") if prefix else ""
        root_name = prefix.rstrip("/").split("/")[-1] if prefix else ""

        root_dict: dict = {
            "id": None,
            "name": root_name,
            "path": norm,
            "type": "folder",
            "size": 0,
            "modified": None,
            **_NO_AUTHORSHIP,
            **_marks(access.appearance(norm) if norm else _SEEN_IN_FULL),
            "entity_actions_allowed": access._actions_allowed_at(norm),
            "children_map": {},
        }
        nodes_by_path: dict[str, dict] = {norm: root_dict}
        truncated = False
        count = 0

        rows = _with_last_edit(
            StorageFile.objects.filter(org_id=org_id, path__startswith=norm)
        ).order_by("path")

        for row in rows:
            if row.path == norm:
                continue
            if not access.appearance(row.path).shown:
                continue

            rel = row.path[len(norm) :]
            parts = rel.rstrip("/").split("/") if rel.rstrip("/") else []
            depth = len(parts)

            is_folder = row.item_type == "folder"

            if max_depth is not None and depth > max_depth:
                parts = parts[:max_depth]
                depth = max_depth
                is_folder = True

            cur_path = norm
            parent = nodes_by_path[cur_path]
            broken = False

            for segment in parts[:-1]:
                cur_path = cur_path + segment + "/"
                if cur_path not in nodes_by_path:
                    if count >= max_entries:
                        truncated = True
                        broken = True
                        break
                    node = {
                        "id": None,
                        "name": segment,
                        "path": cur_path,
                        "type": "folder",
                        "size": 0,
                        "modified": None,
                        **_NO_AUTHORSHIP,
                        **_marks(access.appearance(cur_path)),
                        "entity_actions_allowed": access._actions_allowed_at(cur_path),
                        "children_map": {},
                    }
                    nodes_by_path[cur_path] = node
                    parent["children_map"][segment] = node
                    count += 1
                parent = nodes_by_path[cur_path]

            if broken:
                break

            leaf_name = parts[-1] if parts else ""
            if not leaf_name:
                continue

            leaf_path = cur_path + leaf_name + ("/" if is_folder else "")
            if leaf_path in nodes_by_path:
                continue

            if count >= max_entries:
                truncated = True
                break

            leaf_appearance = access.appearance(leaf_path)
            if not leaf_appearance.viewable:
                node = {
                    "id": None,
                    "name": leaf_name,
                    "path": leaf_path,
                    "type": "folder",
                    "size": 0,
                    "modified": None,
                    **_NO_AUTHORSHIP,
                    **_marks(leaf_appearance),
                    "entity_actions_allowed": access._actions_allowed_at(leaf_path),
                    "children_map": {},
                }
            elif is_folder:
                node = {
                    "id": row.id,
                    "name": leaf_name,
                    "path": leaf_path,
                    "type": "folder",
                    "size": 0,
                    "modified": row.s3_modified.isoformat() if row.s3_modified else None,
                    **_authorship_of(row),
                    **_marks(_SEEN_IN_FULL),
                    "entity_actions_allowed": access._actions_allowed_at(leaf_path),
                    "children_map": {},
                }
            else:
                node = {
                    "id": row.id,
                    "name": leaf_name,
                    "path": leaf_path,
                    "type": "file",
                    "size": row.size or 0,
                    "modified": row.s3_modified.isoformat() if row.s3_modified else None,
                    **_authorship_of(row),
                    **_marks(_SEEN_IN_FULL),
                    "entity_actions_allowed": access._actions_allowed_at(leaf_path),
                    "children_map": None,
                }

            nodes_by_path[leaf_path] = node
            parent["children_map"][leaf_name] = node
            count += 1

        def build(node_dict: dict) -> TreeNode:
            if node_dict["children_map"] is None:
                children = None
            else:
                sorted_children = sorted(
                    node_dict["children_map"].values(),
                    key=lambda n: (n["type"] != "folder", n["name"].lower()),
                )
                children = [build(child) for child in sorted_children]
            return TreeNode(
                id=node_dict["id"],
                name=node_dict["name"],
                path=node_dict["path"],
                type=node_dict["type"],
                size=node_dict["size"],
                modified=node_dict["modified"],
                children=children,
                created_by=node_dict["created_by"],
                created_at=node_dict["created_at"],
                last_edited_by=node_dict["last_edited_by"],
                last_edited_at=node_dict["last_edited_at"],
                limited=node_dict["limited"],
                upload_only=node_dict["upload_only"],
                entity_actions_allowed=node_dict["entity_actions_allowed"],
            )

        return build(root_dict), truncated

    def search(
        self,
        org_id: int,
        q: str,
        path: str = "",
        limit: int = 50,
        offset: int = 0,
        *,
        access: StoragePathAccess,
    ) -> tuple[list[dict], int]:
        """Substring search on filename within an org, with each result's author, last edit and
        the caller's actions on it.

        Only files `access` can view are found and counted. The count stops past
        `_SEARCH_COUNT_CAP`: a total above it means "more than the cap"."""
        qs = StorageFile.objects.filter(org_id=org_id, name__icontains=q, item_type="file")
        qs = access._viewable_stored(qs)

        if path:
            qs = qs.filter(path__startswith=path.rstrip("/") + "/")

        # Each match is masked to be counted, so the count reads no further than it must.
        total = qs.order_by()[: _SEARCH_COUNT_CAP + 1].count()
        rows = (
            _with_last_edit(qs)
            .order_by("path")
            .values(
                "id",
                "path",
                "name",
                "created_by_id",
                "created_at",
                "last_editor_id",
                "last_edit_time",
            )[offset : offset + limit]
        )
        results = [
            {
                "id": row["id"],
                "path": row["path"],
                "name": row["name"],
                "created_by": row["created_by_id"],
                "created_at": represent_authorship_time(row["created_at"]),
                "last_edited_by": row["last_editor_id"],
                "last_edited_at": represent_authorship_time(row["last_edit_time"]),
                "entity_actions_allowed": access._actions_allowed_at(row["path"]),
            }
            for row in rows
        ]
        return results, total

    # --- Cross-org operations (superadmin-only; enforced at the API layer) ---

    def copy_cross_org(
        self,
        src_org_id: int,
        src_path: str,
        dst_org_id: int,
        dst_path: str,
        *,
        user: object | None = None,
        bin_purge: BinPurgeGrant | None = None,
    ) -> list[PurgedBinEntry]:
        """
        Copy a file or folder from one org to another, within the destination
        org's quota. Caller authorization (superadmin) is enforced at the API
        layer. Uses a server-side S3 copy — no data streams through the app.
        Returns the destination org's bin entries purged to make room, which only
        a `bin_purge` grant allows. The copy is recorded in the destination org, naming
        only the entry as it arrived: never the source org's path.
        """
        purged, entry_path = self._copy_within_quota(
            src_org_id, src_path, dst_org_id, dst_path, user=user, bin_purge=bin_purge
        )
        StorageFileSync.record_transfer(UserAction.COPIED, dst_org_id, entry_path, user=user)
        return purged

    def move_cross_org(
        self,
        src_org_id: int,
        src_path: str,
        dst_org_id: int,
        dst_path: str,
        *,
        user: object | None = None,
        bin_purge: BinPurgeGrant | None = None,
    ) -> list[PurgedBinEntry]:
        """
        Move a file or folder from one org to another, within the destination
        org's quota; over quota the source stays untouched. Returns the destination
        org's bin entries purged to make room, which only a `bin_purge` grant
        allows. Caller authorization
        (superadmin) is enforced at the API layer. Non-atomic: if the delete step
        fails after a successful copy, the file will exist in both orgs.

        A move is not a creation: each moved row keeps its author while that user is a
        member of the destination org, and otherwise has none; `user` only authors the
        ancestor folders the move creates there. An existing destination file keeps its
        own author. Every moved row gets `user` as its last editor: the move is an edit in
        the destination org, where the move is recorded as a user action naming only the
        entry as it arrived: never where it came from. The source org records it too,
        naming only the entry that left: never where it went.
        """
        purged, entry_path = self._copy_within_quota(
            src_org_id,
            src_path,
            dst_org_id,
            dst_path,
            user=user,
            authors_by_path_within=self._kept_authors_by_path_within(
                src_org_id, src_path, dst_org_id
            ),
            bin_purge=bin_purge,
        )
        source_path = _stored_source_path(src_path, entry_path)
        # Read before the delete below removes the source row.
        departed = (
            StorageFileSync.describe_entry(src_org_id, source_path) if user is not None else None
        )
        self._backend.delete(self._entry_key(src_org_id, src_path))
        StorageFileSync.on_delete(src_org_id, src_path.rstrip("/"))
        if departed is not None:
            record_user_action(
                action=UserAction.MOVED, org_id=src_org_id, target_description=departed
            )
        StorageFileSync.record_transfer(UserAction.MOVED, dst_org_id, entry_path, user=user)
        return purged
