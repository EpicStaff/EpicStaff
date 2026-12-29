"""The transfer jobs' part in deleting an organization.

The job rows go with the cascade, but their archives live in the storage bucket under
`system/transfers/<job id>/`, outside the organization's prefix, which the cascade and
the storage purge never reach. Once the delete commits they are deleted too.
"""

from loguru import logger
from rbac.governance.organization_deletion import OrganizationDeletionCounts, PostCommitCleanup
from rbac.models import Organization

from import_export.models import TransferJob
from import_export.transfer_jobs.archive_store import TransferArchiveStore


class TransferJobOrganizationDeletion:
    """Deletes a deleted organization's transfer-job archives once the delete commits."""

    def resource_names(self) -> dict[str, str]:
        return {}

    def excluded_resource_labels(self) -> frozenset[str]:
        # Short-lived export/import jobs; their archives are purged after commit.
        return frozenset({TransferJob._meta.label})

    def count_external_artifacts(self, organization: Organization) -> dict[str, int]:
        return {}

    def count(self, organization: Organization) -> OrganizationDeletionCounts:
        # The sweep deletes no row; the jobs go with the cascade.
        return OrganizationDeletionCounts()

    def sweep(self, organization: Organization) -> PostCommitCleanup | None:
        """Delete no row; return the deletion of the job archives, to run after the commit.

        A failed archive delete is only logged: the transfer-job sweep removes archives
        whose job row is gone.
        """
        # Captured now: the job rows go with the cascade that follows.
        job_ids = list(TransferJob.objects.filter(org=organization).values_list("id", flat=True))
        if not job_ids:
            return None

        def delete_archives() -> None:
            store = TransferArchiveStore()
            for job_id in job_ids:
                try:
                    store.delete_job(job_id)
                except Exception as exc:
                    logger.error(
                        "TransferJobOrganizationDeletion transfer_archive_cleanup_failed "
                        "job_id={job_id} error={error}",
                        job_id=job_id,
                        error=exc,
                    )

        return delete_archives
