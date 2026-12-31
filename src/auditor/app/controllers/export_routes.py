import pathlib
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from foundation.schemas import ErrorResponseSchema
from loguru import logger
from pydantic import BaseModel

from app.core import settings
from app.core.security import require_audit_action
from app.domains.base import AuditDomain, BaseScopeArgs
from app.services.export_job_service import (
    MAX_STORED_EXPORTS_PER_ORG,
    MAX_STORED_EXPORTS_PER_USER,
    MAX_UNFINISHED_EXPORTS_PER_ORG,
    MAX_UNFINISHED_EXPORTS_PER_USER,
    ExportJobFailedError,
    ExportJobService,
    JobStatus,
    predates_organization,
    resolve_export_file_path,
)
from app.services.export_write_service import ExportWriteService
from app.services.search_pipeline import SearchPipeline


class ExportJobSummary(BaseModel):
    """Public projection of a stored export job - never exposes the server-side
    file path or failure internals."""

    job_id: str
    status: JobStatus
    format: str
    created_at: float
    expires_at: float
    truncated: bool = False


def _resolve_export_file_path(job_id: str, fmt: str) -> pathlib.Path:
    try:
        return resolve_export_file_path(job_id, fmt)
    except ValueError as error:
        raise HTTPException(404, "Export job not found") from error


def _predates_organization(job: dict, claims: dict) -> bool:
    return predates_organization(job, BaseScopeArgs.from_claims(claims).org_created_at)


async def _get_owned_job(
    job_service: ExportJobService, job_id: str, claims: dict, domain_name: str
) -> dict:
    """Fetch a job and enforce ownership. 404 either way (missing, not yours,
    not your org, created before your org, or not this domain's) so a non-owner
    can't distinguish the cases. Org is checked alongside user_id, not instead
    of it: a user in multiple orgs could otherwise lose AUDIT:export in org A
    and still reach an org-A job via a token minted for org B. Domain is checked
    so a job created under one audit domain can't be downloaded/deleted through
    another domain's export routes even if a job_id ever collided."""
    job = await job_service.get_job(job_id)
    if (
        job is None
        or str(job.get("user_id")) != str(claims["user_id"])
        or str(job.get("org_id")) != str(claims["org_id"])
        or job.get("domain") != domain_name
        or _predates_organization(job, claims)
    ):
        raise HTTPException(404, "Export job not found")
    return job


def build_export_router(domain: AuditDomain) -> APIRouter:
    """Mounts `domain`'s export endpoints under `/api/audit/{domain.name}/export`."""
    router = APIRouter(tags=["Export"])
    pipeline = SearchPipeline.from_domain(domain)
    export_request_model = domain.api.export_request_model

    @router.post(
        f"/api/audit/{domain.name}/export",
        description=(
            "Starts an export job. Limits, counted over every audit domain together: "
            f"{MAX_UNFINISHED_EXPORTS_PER_USER} unfinished exports per user in an organization "
            f"and {MAX_UNFINISHED_EXPORTS_PER_ORG} per organization, past which this answers "
            f"`429`; {MAX_STORED_EXPORTS_PER_USER} stored files per user in an organization and "
            f"{MAX_STORED_EXPORTS_PER_ORG} per organization, past which the oldest finished "
            "exports are deleted when a new one completes."
        ),
        responses={
            429: {
                "model": ErrorResponseSchema,
                "description": "Too many unfinished exports (`too_many_jobs`); none was started.",
            }
        },
    )
    async def start_export(
        body: export_request_model,
        background_tasks: BackgroundTasks,
        request: Request,
        claims: dict = Depends(require_audit_action(domain, "export")),
    ):
        repository = request.app.state.repositories[domain.name]
        job_service = request.app.state.export_job_service
        job_id = str(uuid.uuid4())
        scope = BaseScopeArgs.from_claims(claims)

        await job_service.create_job(
            domain=domain.name,
            job_id=job_id,
            org_id=claims["org_id"],
            user_id=claims["user_id"],
            ttl_seconds=settings.AUDITOR_EXPORT_FILE_TTL_SECONDS,
            format=body.format,
            org_created_at=scope.org_created_at,
        )

        background_tasks.add_task(
            ExportWriteService.run_export,
            job_id,
            body,
            scope,
            pipeline,
            repository,
            job_service,
        )
        return {"job_id": job_id}

    @router.get(f"/api/audit/{domain.name}/export/{{job_id}}")
    async def get_export(
        job_id: str,
        request: Request,
        claims: dict = Depends(require_audit_action(domain, "export")),
    ):
        job_service = request.app.state.export_job_service
        job = await _get_owned_job(job_service, job_id, claims, domain.name)
        if job["status"] == JobStatus.FAILED.value:
            raise ExportJobFailedError
        if job["status"] != JobStatus.COMPLETED.value:
            return JSONResponse({"status": job["status"]}, status_code=202)

        path = _resolve_export_file_path(job_id, job["format"])
        if not path.exists():
            raise HTTPException(status_code=410, detail="Export file has expired")
        ext = path.suffix.lstrip(".")
        media_type = "text/csv" if ext == "csv" else "application/json"

        return FileResponse(path, media_type=media_type, filename=f"audit-export-{job_id}.{ext}")

    @router.get(f"/api/audit/{domain.name}/export")
    async def get_jobs(
        request: Request, claims: dict = Depends(require_audit_action(domain, "export"))
    ) -> list[ExportJobSummary]:
        job_service = request.app.state.export_job_service
        jobs = await job_service.get_jobs_by_user(domain.name, claims["org_id"], claims["user_id"])
        return [
            ExportJobSummary.model_validate(job)
            for job in jobs
            if not _predates_organization(job, claims)
        ]

    @router.delete(f"/api/audit/{domain.name}/export/{{job_id}}")
    async def delete_export(
        job_id: str,
        request: Request,
        claims: dict = Depends(require_audit_action(domain, "export")),
    ):
        job_service = request.app.state.export_job_service
        job = await _get_owned_job(job_service, job_id, claims, domain.name)

        path = _resolve_export_file_path(job_id, job["format"])

        if job["status"] == JobStatus.COMPLETED.value:
            # A file that cannot be deleted keeps its record, or nothing would find it again.
            path.unlink(missing_ok=True)
        await job_service.delete_job(job_id, claims["org_id"], claims["user_id"], domain.name)
        try:
            # The export may have completed since the job was read. If it is still running,
            # it finds no record at its next page and removes its own file.
            path.unlink(missing_ok=True)
        except OSError:
            logger.exception("Could not delete the file of export job {}", job_id)
        return Response(status_code=204)

    return router
