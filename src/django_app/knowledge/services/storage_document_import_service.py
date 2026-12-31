import operator
from dataclasses import dataclass
from enum import StrEnum
from functools import reduce

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import Q, QuerySet
from loguru import logger
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission
from tables.constants.upload_limits import UploadLimits, default_upload_limits
from tables.models import StorageFile
from tables.services.storage_service.manager import StorageManager

from knowledge.exceptions import (
    FileSizeExceededException,
    InvalidFileTypeException,
    NothingToImportException,
    StorageFilesNotFoundException,
    StorageImportLimitExceededException,
)
from knowledge.models import DocumentMetadata
from knowledge.services.document_management_service import DocumentManagementService

# A selection may hold this many candidate files per importable one, so a
# folder with some unsupported or duplicate files still imports, while the
# rows loaded (and the `skipped` list returned) stay bounded.
_CANDIDATES_PER_IMPORTABLE_FILE = 2

_STORAGE_ROW_FIELDS = ("id", "path", "name", "item_type", "size")

# How many imported files the audit log line lists by id and path, and how
# many characters of each path it keeps: together they bound the line at ~21 KB.
_AUDIT_LOGGED_FILES_LIMIT = 100
_AUDIT_LOGGED_PATH_LENGTH = 200


def _shorten_path_for_log(path: str) -> str:
    """Keep the tail of an over-long path: the file name is the useful part."""
    if len(path) <= _AUDIT_LOGGED_PATH_LENGTH:
        return path
    return "…" + path[-(_AUDIT_LOGGED_PATH_LENGTH - 1) :]


def max_storage_selection(limits: UploadLimits | None = None) -> int:
    """Return how many storage ids, or files after folder expansion, one import may select."""
    limits = limits or default_upload_limits()
    return limits.max_archive_entries * _CANDIDATES_PER_IMPORTABLE_FILE


class SkipReason(StrEnum):
    UNSUPPORTED_TYPE = "unsupported_type"
    TOO_LARGE = "too_large"
    DUPLICATE = "duplicate"
    # Provisional wire name, waiting for the project owner's approval.
    EXPORT_NOT_ALLOWED = "export_not_allowed"


@dataclass(frozen=True, slots=True)
class SkippedStorageFile:
    storage_file_id: int
    path: str
    reason: SkipReason

    def to_dict(self) -> dict:
        return {
            "storage_file_id": self.storage_file_id,
            "path": self.path,
            "reason": self.reason.value,
        }


@dataclass(frozen=True, slots=True)
class StorageImportResult:
    documents: list[DocumentMetadata]
    skipped: list[SkippedStorageFile]


@dataclass(frozen=True, slots=True)
class _Candidate:
    """A storage file selected for import, with its size known."""

    storage_file_id: int
    path: str
    name: str
    size: int


class StorageDocumentImportService:
    """Import files from an organization's storage into a knowledge source collection.

    Coordinates only: the storage manager owns the bytes and
    ``DocumentManagementService`` owns creating documents, so an import goes
    through exactly the same validation and transaction as a browser upload.

    Reading a file into a collection exports its content, so every file imported
    needs Export. A file or folder chosen by id that the caller cannot View answers
    like a missing one, and every file chosen by id needs Export, all or nothing. A
    file reached through a chosen folder is taken as the caller sees the folder: one
    the caller cannot View is left out unseen, one without Export is skipped and
    reported.

    Args:
        entity_permissions: What the caller may do on the files of the organization.
    """

    def __init__(
        self, storage_manager: StorageManager, *, entity_permissions: EntityPermissionResolver
    ):
        self._storage_manager = storage_manager
        self._entity_permissions = entity_permissions
        self._file_kind = kind_for("file")

    def import_files(
        self,
        actor: str,
        org_id: int,
        collection_id: int,
        storage_file_ids: list[int],
        *,
        user: object | None,
    ) -> StorageImportResult:
        """Copy the selected storage files into a collection as new documents.

        Folders are expanded to every non-system file beneath them. Files the
        collection cannot take (unsupported type, too large, or already present
        with the same name and size) are skipped rather than failing the import.
        Unsupported types are dropped first; the remaining files are then held
        to the count limit — including ones later skipped as too large or
        duplicate, since telling needs their size — before any size the index
        lacks is read from the object store. The total-size limit is checked
        before any bytes are downloaded. Size lookups and downloads run one at a
        time; the count limit bounds that latency. Indexing is not started.

        Args:
            actor: Who is importing, as an audit label built by the caller
                (e.g. ``"user:5"`` or ``"system api_key:12"``). Recorded in the
                audit log line written after a successful import.
            org_id: The caller's active organization. Every storage id and the
                target collection must belong to it.
            collection_id: Target collection. One in another organization is
                treated exactly like a missing one, so the import cannot write
                outside ``org_id`` even if the caller skipped its own check.
            storage_file_ids: Ids of files and/or folders.
            user: The requesting user, recorded as the collection's last editor
                when any document is created, as for a direct upload. Has no
                default so a caller cannot omit it unnoticed; None records no edit.

        Raises:
            StorageFilesNotFoundException: An id is missing, in another org, a
                system file or not viewable by the caller — or a file's bytes are
                gone from the object store.
            EntityPermissionDeniedError: Some supported file chosen by id lacks
                Export; nothing is imported.
            NothingToImportException: Every selected file was skipped.
            StorageImportLimitExceededException: Too many files or bytes selected.
            CollectionNotFoundException: The collection does not exist, belongs to
                another organization, or was deleted during the import. Checked
                under the collection lock just before the write, so a selection
                the collection could never take (only unsupported or too-large
                files) raises NothingToImportException first, as it would for a
                missing collection.
            UploadRejectedException: The downloaded files failed upload
                validation (``FileValidator``, or a downloaded file over the
                per-file size limit its indexed size was under).
        """
        limits = default_upload_limits()
        max_candidates = max_storage_selection(limits)

        requested_rows = self._load_requested_rows(org_id, storage_file_ids, max_candidates)
        file_rows = self._expand_folders(org_id, requested_rows, max_candidates)
        supported_rows, skipped = self._drop_unsupported_types(file_rows)
        chosen_file_ids = {row.id for row in requested_rows if row.item_type == "file"}
        supported_rows, export_skips = self._keep_exportable(supported_rows, chosen_file_ids)
        skipped.extend(export_skips)
        self._check_file_count(supported_rows, limits)

        candidates = [self._with_known_size(org_id, row) for row in supported_rows]
        importable, size_or_duplicate_skips = self._split_importable(
            org_id, collection_id, candidates
        )
        skipped.extend(size_or_duplicate_skips)

        if not importable:
            raise NothingToImportException(skipped)

        self._check_total_size(importable, limits)
        downloads = self._download_all(org_id, importable, limits)

        documents, duplicate_files = DocumentManagementService.upload_new_files_batch(
            collection_id=collection_id, uploaded_files=list(downloads), org_id=org_id, user=user
        )
        # Another import may have added the same files since the first check.
        skipped.extend(
            SkippedStorageFile(
                storage_file_id=downloads[duplicate].storage_file_id,
                path=downloads[duplicate].path,
                reason=SkipReason.DUPLICATE,
            )
            for duplicate in duplicate_files
        )
        if not documents:
            raise NothingToImportException(skipped)

        duplicates_at_write = set(duplicate_files)
        imported = [
            candidate
            for uploaded_file, candidate in downloads.items()
            if uploaded_file not in duplicates_at_write
        ]
        self._log_import(actor, org_id, collection_id, imported, len(skipped))
        return StorageImportResult(documents=documents, skipped=skipped)

    @staticmethod
    def _log_import(
        actor: str,
        org_id: int,
        collection_id: int,
        imported: list[_Candidate],
        skipped_count: int,
    ) -> None:
        # Audit record: who copied which storage files into which collection.
        # Ids and paths only, never contents. The list is bounded; the tuples
        # render with repr(), so control characters in a path are escaped
        # rather than forging extra log lines. bind(audit=True) exempts the
        # line from the stdout sink's 200-character truncation
        # (utils.logger.truncate_filter), which would otherwise drop the ids.
        logged_files = [
            (candidate.storage_file_id, _shorten_path_for_log(candidate.path))
            for candidate in imported[:_AUDIT_LOGGED_FILES_LIMIT]
        ]
        logger.bind(audit=True).info(
            "Storage import: {} in org {} imported {} storage file(s) into "
            "collection {} (skipped {}); files (storage_file_id, path), first {} of {}: {}",
            actor,
            org_id,
            len(imported),
            collection_id,
            skipped_count,
            len(logged_files),
            len(imported),
            logged_files,
        )

    def _load_requested_rows(
        self, org_id: int, storage_file_ids: list[int], max_candidates: int
    ) -> list[StorageFile]:
        unique_ids = set(storage_file_ids)
        if len(unique_ids) > max_candidates:
            raise StorageImportLimitExceededException(
                f"Cannot select more than {max_candidates} storage items at once"
            )

        requested = StorageFile.objects.filter(org_id=org_id, id__in=unique_ids, is_system=False)
        rows = list(self._viewable(requested).only(*_STORAGE_ROW_FIELDS))
        # One generic 404 for the whole request, so the response never tells
        # which of the ids exists in another organization.
        if len(rows) != len(unique_ids):
            raise StorageFilesNotFoundException()
        return rows

    def _expand_folders(
        self, org_id: int, requested_rows: list[StorageFile], max_candidates: int
    ) -> list[StorageFile]:
        rows_by_id = {row.id: row for row in requested_rows if row.item_type == "file"}
        folder_paths = [row.path for row in requested_rows if row.item_type == "folder"]

        if folder_paths:
            under_any_folder = reduce(
                operator.or_, (Q(path__startswith=path) for path in folder_paths)
            )
            nested = StorageFile.objects.filter(
                under_any_folder, org_id=org_id, item_type="file", is_system=False
            )
            nested_files = (
                self._viewable(nested)
                .only(*_STORAGE_ROW_FIELDS)
                .order_by("path")[: max_candidates + 1]
            )
            rows_by_id.update((row.id, row) for row in nested_files)

        if len(rows_by_id) > max_candidates:
            raise StorageImportLimitExceededException(
                f"The selection contains more than {max_candidates} files; "
                f"narrow it down and import at most {max_candidates} at once"
            )

        return sorted(rows_by_id.values(), key=lambda row: row.path)

    def _keep_exportable(
        self, file_rows: list[StorageFile], chosen_file_ids: set[int]
    ) -> tuple[list[StorageFile], list[SkippedStorageFile]]:
        """Require Export on the files chosen by id; skip the folder-reached ones without it.

        Raises:
            EntityPermissionDeniedError: A file chosen by id lacks Export.
        """
        self._entity_permissions.assert_can(
            self._file_kind,
            [row.id for row in file_rows if row.id in chosen_file_ids],
            Permission.EXPORT,
            not_found=StorageFilesNotFoundException(),
        )
        exportable: list[StorageFile] = []
        skipped: list[SkippedStorageFile] = []
        for row in file_rows:
            # Each row carries the caller's actions from `_viewable`: no query per row.
            if row.id in chosen_file_ids or self._entity_permissions.can(
                self._file_kind, row, Permission.EXPORT
            ):
                exportable.append(row)
            else:
                skipped.append(
                    SkippedStorageFile(
                        storage_file_id=row.id, path=row.path, reason=SkipReason.EXPORT_NOT_ALLOWED
                    )
                )
        return exportable, skipped

    def _viewable(self, storage_files: QuerySet) -> QuerySet:
        """Narrow `storage_files` to the ones the caller may View."""
        return self._entity_permissions.accessible(self._file_kind, queryset=storage_files)

    @staticmethod
    def _drop_unsupported_types(
        file_rows: list[StorageFile],
    ) -> tuple[list[StorageFile], list[SkippedStorageFile]]:
        supported_rows: list[StorageFile] = []
        skipped: list[SkippedStorageFile] = []
        for row in file_rows:
            try:
                DocumentManagementService.validate_file_type(row.name)
            except InvalidFileTypeException:
                skipped.append(
                    SkippedStorageFile(
                        storage_file_id=row.id, path=row.path, reason=SkipReason.UNSUPPORTED_TYPE
                    )
                )
            else:
                supported_rows.append(row)
        return supported_rows, skipped

    @staticmethod
    def _check_file_count(supported_rows: list[StorageFile], limits: UploadLimits) -> None:
        # Checked before any size lookup, so the lookups are bounded by the
        # same limit as the downloads.
        if len(supported_rows) > limits.max_archive_entries:
            raise StorageImportLimitExceededException(
                f"Cannot import {len(supported_rows)} files at once; "
                f"the limit is {limits.max_archive_entries}"
            )

    def _with_known_size(self, org_id: int, row: StorageFile) -> _Candidate:
        size = row.size
        if size is None:
            # The index has no size for some rows (StorageFileSync.on_copy
            # records none); trusting 0 would let any file past the limits.
            try:
                size = self._storage_manager.object_size(org_id, row.path)
            except FileNotFoundError as error:
                raise self._missing_object(org_id, row.id, row.path) from error
        return _Candidate(storage_file_id=row.id, path=row.path, name=row.name, size=size)

    @staticmethod
    def _split_importable(
        org_id: int, collection_id: int, candidates: list[_Candidate]
    ) -> tuple[list[_Candidate], list[SkippedStorageFile]]:
        # Scoped to the org too: this runs before the org-checked lookup under the
        # collection lock, and a duplicate skip computed from another org's
        # collection would tell the caller which files that collection holds.
        taken_name_sizes = set(
            DocumentMetadata.objects.filter(
                source_collection_id=collection_id, source_collection__org_id=org_id
            ).values_list("file_name", "file_size")
        )

        importable: list[_Candidate] = []
        skipped: list[SkippedStorageFile] = []
        for candidate in candidates:
            reason = StorageDocumentImportService._skip_reason(candidate, taken_name_sizes)
            if reason is None:
                importable.append(candidate)
                # Two storage files with the same name and size in different
                # folders would become duplicates of each other in the collection.
                taken_name_sizes.add((candidate.name, candidate.size))
            else:
                skipped.append(
                    SkippedStorageFile(
                        storage_file_id=candidate.storage_file_id,
                        path=candidate.path,
                        reason=reason,
                    )
                )

        return importable, skipped

    @staticmethod
    def _skip_reason(
        candidate: _Candidate, taken_name_sizes: set[tuple[str, int]]
    ) -> SkipReason | None:
        # The type was already screened by _drop_unsupported_types.
        try:
            DocumentManagementService.validate_file_metadata(candidate.name, candidate.size)
        except FileSizeExceededException:
            return SkipReason.TOO_LARGE

        if (candidate.name, candidate.size) in taken_name_sizes:
            return SkipReason.DUPLICATE
        return None

    @staticmethod
    def _check_total_size(importable: list[_Candidate], limits: UploadLimits) -> None:
        total_bytes = sum(candidate.size for candidate in importable)
        if total_bytes > limits.max_total_bytes:
            raise StorageImportLimitExceededException(
                f"Total import size is {total_bytes} bytes, over the limit of "
                f"{limits.max_total_bytes} bytes"
            )

    def _download_all(
        self, org_id: int, importable: list[_Candidate], limits: UploadLimits
    ) -> dict[SimpleUploadedFile, _Candidate]:
        # Keyed by the file object itself (identity hash), so duplicates that
        # upload_new_files_batch hands back map to their storage rows.
        downloads: dict[SimpleUploadedFile, _Candidate] = {}
        downloaded_bytes = 0
        for candidate in importable:
            try:
                content = self._storage_manager.download(org_id, candidate.path).content
            except FileNotFoundError as error:
                raise self._missing_object(
                    org_id, candidate.storage_file_id, candidate.path
                ) from error

            # The index can understate a size (the object changed after it was
            # indexed), so the pre-download total alone does not bound memory.
            # This bounds the running sum of downloaded bytes: at most the
            # budget plus one object, since each object is read whole before
            # it is counted. A single object is not capped.
            downloaded_bytes += len(content)
            if downloaded_bytes > limits.max_total_bytes:
                raise StorageImportLimitExceededException(
                    f"Total import size is over the limit of {limits.max_total_bytes} bytes"
                )
            downloads[SimpleUploadedFile(candidate.name, content)] = candidate
        return downloads

    @staticmethod
    def _missing_object(
        org_id: int, storage_file_id: int, path: str
    ) -> StorageFilesNotFoundException:
        # The index row exists but the object does not (drift, or deleted
        # concurrently). Report it like any other missing id.
        logger.warning(
            "Storage file {} ({}) has no object in org {}", storage_file_id, path, org_id
        )
        return StorageFilesNotFoundException()
