"""Running export and import jobs in the background, and sweeping old ones away."""

import os
from datetime import datetime, timedelta
from functools import partial
from uuid import UUID

from django.conf import settings
from django.utils import timezone
from foundation.transport.http.errors import ClientValidationError as ProxiedServiceValidationError
from rbac.access.asserts import assert_org_permission
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from tables.clients.errors import ClientError, ClientValidationError
from tables.utils.helpers import generate_file_name
from user_audit.actor import Actor
from utils.exception_handler import client_error_as_api_exception
from utils.exceptions import CustomAPIExeption
from utils.logger import logger

from import_export.archive import temporary_archive
from import_export.enums import EntityType
from import_export.exceptions import TransferJobArchiveRemovedError
from import_export.models import TransferJob
from import_export.permissions import ExportAccessPolicy
from import_export.registry import entity_registry
from import_export.schemas import ImportSettings
from import_export.services.import_export_service import ViewSetImportExportService
from import_export.transfer_jobs.archive_store import TransferArchiveStore
from import_export.transfer_jobs.export_definitions import TransferJobError, export_definition
from import_export.utils import flatten_error_detail, raised_error_code

# At most this many archives without a job row are deleted per sweep; the rest wait
# for the next one.
MAX_ORPHANED_ARCHIVES_PER_SWEEP = 100

# A job still running after this long was cut off (its container stopped), and one still
# queued after this long lost its stream entry; the sweep fails both.
TRANSFER_JOB_STALE_AFTER = timedelta(hours=2)

# Export archives one user keeps stored in one organization. Each one sits in the
# shared bucket, outside every organization's quota, until it expires; when an
# export completes, the archives of that user's older completed exports past this
# many are deleted.
MAX_STORED_EXPORTS_PER_USER = 10

EXPORT_ARCHIVE_NAME = "export.zip"
IMPORT_ARCHIVE_NAME = "import.zip"

# Left on a completed export whose archive was deleted to keep the newest
# `MAX_STORED_EXPORTS_PER_USER`, so its status says what its download answers.
ARCHIVE_REMOVED_ERROR = {
    "code": TransferJobArchiveRemovedError.default_code,
    "message": TransferJobArchiveRemovedError.default_detail,
}


def public_error(error: Exception, kind: str) -> dict:
    """Describe `error` for the job's creator: a code and a message, never a traceback.

    Args:
        kind: The job's `TransferJob.Kind`; a refusal from the knowledge service means
            a bad archive on import and an index being rebuilt on export.
    """
    if isinstance(error, TransferJobError):
        return {"code": error.code, "message": error.message}
    if isinstance(error, ValidationError):
        code = raised_error_code(error.detail) or "invalid_file"
        return {"code": code, "message": flatten_error_detail(error.detail)}
    # PermissionDenied, and the 403 a creator who left the organization gets.
    if isinstance(error, PermissionDenied) or getattr(error, "status_code", None) == 403:
        return {"code": "permission_denied", "message": str(error.detail)}
    if isinstance(error, ClientValidationError):
        if kind == TransferJob.Kind.IMPORT:
            return {
                "code": "invalid_archive",
                "message": "The knowledge service refused the graph index in the archive.",
            }
        return {
            "code": "collection_changed",
            "message": "A graph index is being rebuilt; export again once it is ready.",
        }
    if isinstance(error, ProxiedServiceValidationError):
        # A proxied service, such as the sandbox, refused what the file declares: the
        # creator gets its words. Any other 4xx (401, 403, 404, 409, 429) is this
        # gateway's own call going wrong, not the file, so it stays an internal error.
        translated = client_error_as_api_exception(error)
        return {"code": "invalid_file", "message": flatten_error_detail(translated.detail)}
    if isinstance(error, ClientError):
        return {
            "code": "knowledge_service_unavailable",
            "message": "The knowledge service could not be reached.",
        }
    # A project error names itself (e.g. `export_cycle_detected`); the creator sees that code.
    if isinstance(error, CustomAPIExeption):
        return {"code": error.default_code, "message": flatten_error_detail(error.detail)}
    if isinstance(error, APIException):
        return {"code": "invalid_file", "message": flatten_error_detail(error.detail)}
    return {"code": "internal_error", "message": "The job failed unexpectedly."}


class TransferJobRunner:
    """Run one job with its creator's permissions in its organization."""

    def __init__(self, store: TransferArchiveStore | None = None):
        self._store = store if store is not None else TransferArchiveStore()

    def run(self, job_id: UUID) -> None:
        """Run the job if it is still queued; anything else is left alone.

        The job ends `completed` or `failed`; temporary files are always removed,
        and an import's uploaded archive is deleted once the import is done.
        """
        # Claiming by status lets a re-delivered entry find the job already taken.
        started_at = timezone.now()
        # update() skips auto_now, so updated_at is set by hand here and in the sweep.
        claimed = TransferJob.objects.filter(pk=job_id, status=TransferJob.Status.QUEUED).update(
            status=TransferJob.Status.RUNNING, started_at=started_at, updated_at=started_at
        )
        if not claimed:
            logger.info("Transfer job {} is not queued any more; skipped", job_id)
            return

        job = TransferJob.objects.select_related("created_by", "api_key").get(pk=job_id)
        try:
            if job.created_by is None:
                raise TransferJobError("creator_missing", "The user who started the job is gone.")
            if job.kind == TransferJob.Kind.EXPORT:
                self._export(job)
            else:
                self._import(job)
            job.status = TransferJob.Status.COMPLETED
        except Exception as error:
            logger.exception("Transfer job {} failed", job_id)
            job.status = TransferJob.Status.FAILED
            job.error = public_error(error, job.kind)
        finally:
            self._finish(job)

    def _finish(self, job: TransferJob) -> None:
        """Record the outcome, unless the sweep failed or deleted the job meanwhile.

        Written only over a row still `running`, so an outcome never overwrites the
        sweep's. A completed export makes room for itself by deleting the creator's
        older archives (past `MAX_STORED_EXPORTS_PER_USER`). Everything stored under the
        job is deleted when nobody will download it: an import's upload once the import
        is done, a failed job's (an export may have stored all or part of its archive
        before failing), and an export the sweep took over meanwhile.
        """
        finished_at = timezone.now()
        # update() skips auto_now, so updated_at is set by hand.
        recorded = TransferJob.objects.filter(pk=job.id, status=TransferJob.Status.RUNNING).update(
            status=job.status,
            archive_key=job.archive_key,
            file_name=job.file_name,
            result=job.result,
            error=job.error,
            finished_at=finished_at,
            updated_at=finished_at,
        )
        if (
            recorded
            and job.kind == TransferJob.Kind.EXPORT
            and job.status == TransferJob.Status.COMPLETED
        ):
            self._remove_older_export_archives(job)
        if not recorded:
            logger.warning(
                "Transfer job {} was failed or deleted while it ran; its {} outcome is dropped",
                job.id,
                job.status,
            )
        if (
            job.kind == TransferJob.Kind.IMPORT
            or job.status == TransferJob.Status.FAILED
            or (not recorded and job.archive_key)
        ):
            self._delete_archives(job)

    def _export(self, job: TransferJob) -> None:
        definition = export_definition(job.main_entity)
        user, org_id = job.created_by, job.org_id
        resource_type = definition.resource_type_for(job.request)
        not_found = TransferJobError("not_found", "Some of the requested items do not exist.")
        # Checked again here: the creator's rights may have changed since the job was queued.
        # Read once for every check before the archive is stored, and once again after.
        effective = assert_org_permission(user, org_id, resource_type, definition.permission)
        item_count = definition.item_count(job.request)
        selected = definition.selected_items(user=user, org_id=org_id, request=job.request)
        if not item_count or selected.count() != item_count:
            raise not_found
        # And on every item, by the creator's own rules.
        definition._assert_may_export(
            selected,
            request=job.request,
            entity_permissions=EntityPermissionResolver(effective, org_id),
            not_found=not_found,
        )

        artifact = definition.write_archive(
            job, selected, policy=ExportAccessPolicy(effective, org_id), org_id=org_id
        )
        try:
            # The cap bounds what one job may leave in the shared bucket. It is the
            # import jobs' upload cap too, so a flow, agent or collection archive past
            # it would be refused on import.
            if os.path.getsize(artifact.path) > settings.MAX_KNOWLEDGE_ARCHIVE_SIZE:
                raise TransferJobError(
                    "archive_too_large",
                    "The export is larger than the archive size limit. Export fewer items, "
                    "or export them without their knowledge.",
                )
            # Checked again before anything is stored: writing the archive can take long,
            # and an archive its creator may no longer export would be stored for nobody
            # (its download re-checks the same right). Revoked after this point, the job
            # completes, and its download is refused like one whose right was revoked
            # after completion. The items are read again: one deleted meanwhile is no
            # longer asked about, as on download.
            effective = assert_org_permission(user, org_id, resource_type, definition.permission)
            definition._assert_may_export(
                selected,
                request=job.request,
                entity_permissions=EntityPermissionResolver(effective, org_id),
                not_found=not_found,
            )
            with open(artifact.path, "rb") as archive:
                job.archive_key = self._store.upload_file(job.id, EXPORT_ARCHIVE_NAME, archive)
        finally:
            os.unlink(artifact.path)

        file_name = generate_file_name(artifact.base_name, prefix=definition.file_prefix)
        job.file_name = file_name.removesuffix(".json") + ".zip"
        job.result = {
            "excluded": [
                {
                    "entity_type": str(item.entity_type),
                    "entity_id": item.entity_id,
                    "name": item.name,
                }
                for item in artifact.excluded
            ]
        }

    def _import(self, job: TransferJob) -> None:
        entity_type = EntityType(job.main_entity)
        resource_type = entity_registry.get_strategy(entity_type).resource_type
        user, org_id = job.created_by, job.org_id
        assert_org_permission(user, org_id, resource_type, Permission.CREATE)
        settings = ImportSettings(**job.request.get("settings", {}))
        if settings.replace_existing:
            # Edit on some item; on the very flow it replaces, when the import writes over
            # it (`GraphStrategy._assert_may_replace`).
            assert_org_permission(user, org_id, resource_type, Permission.UPDATE)

        with temporary_archive(partial(self._store.download_to, job.archive_key)) as path:
            job.result = ViewSetImportExportService(entity_type).import_archive(
                path,
                org_id=org_id,
                user=user,
                settings=settings,
                main_entity=entity_type,
                # The job runs outside the request that started it: what it creates is
                # recorded as that request's caller, its creator with the key it used.
                actor=Actor(
                    user_id=user.pk,
                    email=user.email,
                    api_key_name=job.api_key.name if job.api_key else None,
                ),
            )

    def _remove_older_export_archives(self, job: TransferJob) -> None:
        """Delete the archives of the creator's completed exports in the org past the newest few.

        Each removed job stays `completed`, with no archive and the error
        `archive_removed`, so its status and download say why. An archive that
        could not be deleted keeps its job as it was, to be tried again at the next
        export; the sweep deletes it with its job at the latest.
        """
        older = (
            TransferJob.objects.filter(
                org_id=job.org_id,
                created_by_id=job.created_by_id,
                kind=TransferJob.Kind.EXPORT,
                status=TransferJob.Status.COMPLETED,
            )
            .exclude(archive_key="")
            .order_by("-finished_at", "-created_at")
            .values_list("pk", flat=True)[MAX_STORED_EXPORTS_PER_USER:]
        )
        for job_id in older:
            try:
                self._store.delete_job(job_id)
            except Exception:
                logger.exception("Could not delete the archive of older export job {}", job_id)
                continue
            TransferJob.objects.filter(pk=job_id).update(
                archive_key="",
                error=ARCHIVE_REMOVED_ERROR,
                updated_at=timezone.now(),
            )

    def _delete_archives(self, job: TransferJob) -> None:
        try:
            self._store.delete_job(job.id)
        except Exception:
            logger.exception("Could not delete the archive of transfer job {}", job.id)


def sweep_transfer_jobs(now: datetime, store: TransferArchiveStore | None = None) -> dict:
    """Delete expired jobs with their archives, and fail jobs left running or never started.

    Also deletes stored archives that have no job row (an import refused after its
    upload whose own cleanup failed, or a job deleted without its archive), once
    they are older than `TRANSFER_ARCHIVE_TTL`.

    Returns how many jobs were deleted, failed while running, and failed before
    starting, and how many archives without a job were deleted.
    """
    store = store if store is not None else TransferArchiveStore()
    stale_before = now - TRANSFER_JOB_STALE_AFTER

    interrupted = TransferJob.objects.filter(
        status=TransferJob.Status.RUNNING, started_at__lt=stale_before
    ).update(
        status=TransferJob.Status.FAILED,
        finished_at=now,
        updated_at=now,
        error={"code": "job_interrupted", "message": "The job stopped before it finished."},
    )
    # Its stream entry was lost (or is stuck pending under a container that is gone).
    not_started = TransferJob.objects.filter(
        status=TransferJob.Status.QUEUED, created_at__lt=stale_before
    ).update(
        status=TransferJob.Status.FAILED,
        finished_at=now,
        updated_at=now,
        error={"code": "job_not_started", "message": "The job never started."},
    )

    deleted = 0
    for job_id in TransferJob.objects.filter(expires_at__lte=now).values_list("id", flat=True):
        try:
            store.delete_job(job_id)
        except Exception:
            # Kept for the next sweep: deleting the row would orphan the archive.
            logger.exception("Could not delete the archive of expired transfer job {}", job_id)
            continue
        TransferJob.objects.filter(pk=job_id).delete()
        deleted += 1

    orphans_deleted = _delete_orphaned_archives(now, store)

    return {
        "deleted": deleted,
        "interrupted": interrupted,
        "not_started": not_started,
        "orphans_deleted": orphans_deleted,
    }


def _delete_orphaned_archives(now: datetime, store: TransferArchiveStore) -> int:
    # Only archives older than a job's whole lifetime: a younger one may belong to
    # an import whose row is about to be created after its upload.
    stored_before = now - timedelta(seconds=settings.TRANSFER_ARCHIVE_TTL)
    old_job_ids = [
        job_id for job_id, modified in store.list_jobs().items() if modified <= stored_before
    ]
    with_row = set(TransferJob.objects.filter(pk__in=old_job_ids).values_list("id", flat=True))
    orphans = [job_id for job_id in old_job_ids if job_id not in with_row]
    if len(orphans) > MAX_ORPHANED_ARCHIVES_PER_SWEEP:
        logger.warning(
            "{} transfer archives have no job; deleting {} now, the rest next sweep",
            len(orphans),
            MAX_ORPHANED_ARCHIVES_PER_SWEEP,
        )

    deleted = 0
    for job_id in orphans[:MAX_ORPHANED_ARCHIVES_PER_SWEEP]:
        try:
            store.delete_job(job_id)
        except Exception:
            logger.exception("Could not delete the transfer archive {} that has no job", job_id)
            continue
        logger.info("Deleted the transfer archive {} that has no job", job_id)
        deleted += 1
    return deleted
