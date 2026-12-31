import asyncio
import itertools
import math
import pathlib
from collections import Counter
from collections.abc import Iterable
from enum import StrEnum
from time import time

from app.core import settings
from loguru import logger
from redis.asyncio import Redis
from redis.exceptions import RedisError
from src.shared.audit.export_jobs import (
    JOB_KEY_PREFIX,
    deregister_job,
    org_jobs_key,
    register_job,
    user_jobs_key,
)

JOB_HASH_TTL_SAFETY_MARGIN_SECONDS = 60 * 60 * 24

# Exports one user may have running in one organization, and one organization in all.
MAX_UNFINISHED_EXPORTS_PER_USER = 3
MAX_UNFINISHED_EXPORTS_PER_ORG = 10

# Export files kept on the disk every organization shares. When an export completes,
# the oldest completed ones past these limits are deleted, whoever's they are.
MAX_STORED_EXPORTS_PER_USER = 10
MAX_STORED_EXPORTS_PER_ORG = 30

# A running export records its progress at every page. One silent for this long was cut
# off (its auditor was killed): it is not counted, and its partial file is deleted.
UNFINISHED_EXPORT_STALE_AFTER_SECONDS = 60 * 60 * 2

# A registration starts over only when another one changed the same organization's
# jobs meanwhile, so far fewer attempts are enough unless something outside this
# service keeps writing the index.
MAX_REGISTRATION_ATTEMPTS = 50


class JobStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"


class ExportJobFailedError(Exception):
    """A download asked for a job whose export ended in `JobStatus.FAILED`.

    The cause was logged when the job failed; the caller only learns that it did.
    """

    code = "export_failed"
    detail = "Export job failed."


class TooManyExportJobsError(Exception):
    """Starting an export would pass the caller's or the organization's unfinished-export limit."""

    code = "too_many_jobs"
    detail = "Too many exports are running; wait for one to finish."


def resolve_export_file_path(job_id: str, fmt: str | None) -> pathlib.Path:
    """Rebuild an export file's path from the job id and format, never from the stored `file_path`.

    The job hash and the job indexes are writable by anything on sandbox-network, so
    a forged path (`/proc/self/environ`) or job id (`../x`) must never lead a read or
    a delete outside the export directory.

    Raises:
        ValueError: The format is unknown, or the path is outside the export directory.
    """
    export_dir = pathlib.Path(settings.AUDITOR_EXPORT_DATA_DIR).resolve()
    path = (export_dir / f"{job_id}.{fmt}").resolve()
    if fmt not in ("csv", "json") or not path.is_relative_to(export_dir):
        raise ValueError(f"No export file for job {job_id!r} with format {fmt!r}")
    return path


def _parse_time(value: str | None) -> float:
    """Return a stored time in epoch seconds, or 0 when a forged or incomplete hash holds none."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return 0.0
    return seconds if math.isfinite(seconds) else 0.0


def predates_organization(job: dict, org_created_at: float) -> bool:
    """Whether the job was created before the organization now holding its id was.

    Such a job belongs to a deleted organization that had the same id (and a user
    that had the same id), so its file holds that organization's events. A
    `created_at` that is not a number counts as predating, so it fails closed.
    """
    return _parse_time(job.get("created_at")) < org_created_at


def _is_abandoned(job: dict, now: float) -> bool:
    """Whether a pending job has shown no progress for so long that nothing is writing it."""
    last_active_at = _parse_time(job.get("active_at")) or _parse_time(job.get("created_at"))
    # Both ways, so that a forged time in the future cannot hold a slot for good.
    return abs(now - last_active_at) >= UNFINISHED_EXPORT_STALE_AFTER_SECONDS


def _assert_below_unfinished_limits(
    jobs: list[dict], *, user_id: int, org_created_at: float, now: float
) -> None:
    unfinished = [
        job
        for job in jobs
        if job["status"] == JobStatus.PENDING.value
        and not _is_abandoned(job, now)
        and not predates_organization(job, org_created_at)
    ]
    of_user = sum(job.get("user_id") == str(user_id) for job in unfinished)
    if (
        of_user >= MAX_UNFINISHED_EXPORTS_PER_USER
        or len(unfinished) >= MAX_UNFINISHED_EXPORTS_PER_ORG
    ):
        raise TooManyExportJobsError


def _finished_at(job: dict) -> float:
    # Jobs completed before the finish time was recorded have only `created_at`.
    return _parse_time(job.get("finished_at")) or _parse_time(job.get("created_at"))


def _over_stored_limits(jobs: list[dict]) -> list[dict]:
    """Return the completed jobs left over once the newest ones filled both limits."""
    completed = [job for job in jobs if job["status"] == JobStatus.COMPLETED.value]
    kept_by_user: Counter[str | None] = Counter()
    left_over = []
    for job in sorted(completed, key=_finished_at, reverse=True):
        user_id = job.get("user_id")
        if (
            kept_by_user[user_id] < MAX_STORED_EXPORTS_PER_USER
            and kept_by_user.total() < MAX_STORED_EXPORTS_PER_ORG
        ):
            kept_by_user[user_id] += 1
        else:
            left_over.append(job)
    return left_over


class ExportJobService:
    def __init__(self, redis_client: Redis):
        self._redis = redis_client

    async def create_job(
        self,
        *,
        domain: str,
        job_id: str,
        org_id: int,
        user_id: int,
        ttl_seconds: int,
        format: str,
        org_created_at: float,
    ) -> None:
        """Register a pending export job, unless the user or the organization has too many.

        The count and the registration are one atomic step: the organization's index is
        WATCHed, and every registration writes it, so of two simultaneous requests for
        the last slot one starts over and sees the other's job.

        Args:
            org_created_at: Jobs created before it belong to a deleted organization that
                had the same id and are not counted.

        Raises:
            TooManyExportJobsError: A limit is reached; nothing was registered.
        """
        now = time()
        expires_at = now + ttl_seconds
        mapping = {
            "domain": domain,
            "status": JobStatus.PENDING.value,
            "org_id": org_id,
            "user_id": user_id,
            "created_at": now,
            "expires_at": expires_at,
            "file_path": "",
            "format": format,
        }
        await self._remove_abandoned_exports(org_id, now)

        org_key = org_jobs_key(org_id)
        attempts = itertools.count(1)

        async def _register_if_allowed(pipe) -> None:
            if next(attempts) > MAX_REGISTRATION_ATTEMPTS:
                raise TooManyExportJobsError
            job_ids = await pipe.smembers(org_key)
            jobs = await self._get_limited_jobs(org_id, job_ids)
            _assert_below_unfinished_limits(
                jobs, user_id=user_id, org_created_at=org_created_at, now=now
            )
            pipe.multi()
            # Failed and expired jobs never count again; dropping them keeps the index small.
            uncounted_ids = job_ids - {job["job_id"] for job in jobs}
            if uncounted_ids:
                pipe.srem(org_key, *uncounted_ids)
            register_job(
                pipe,
                domain=domain,
                job_id=job_id,
                org_id=org_id,
                user_id=user_id,
                mapping=mapping,
                hash_ttl_seconds=ttl_seconds + JOB_HASH_TTL_SAFETY_MARGIN_SECONDS,
                expires_at=expires_at,
            )

        await self._redis.transaction(_register_if_allowed, org_key)

    async def mark_done(self, job_id: str, file_path: str, truncated: bool) -> bool:
        return await self._update_existing_job(
            job_id,
            {
                "status": JobStatus.COMPLETED.value,
                "finished_at": time(),
                "file_path": file_path,
                "truncated": str(truncated),
            },
        )

    async def mark_failed(self, job_id: str) -> bool:
        return await self._update_existing_job(job_id, {"status": JobStatus.FAILED.value})

    async def remove_exports_over_stored_limits(self, org_id: int) -> None:
        """Delete the oldest completed exports, file and record, past the stored-export limits.

        Exports of a deleted organization that had the same id finished before any of
        this one's, so they go first and never cost it a file.

        Never raises: the caller's export is already completed. A job that could not be
        deleted is logged and kept, to be tried again when the next export completes.
        The manager's sweep deletes it at its expiry at the latest.
        """
        try:
            job_ids = await self._redis.smembers(org_jobs_key(org_id))
            left_over = _over_stored_limits(await self._get_limited_jobs(org_id, job_ids))
        except Exception:
            logger.exception("Could not check the stored exports of organization {}", org_id)
            return

        await self._delete_exports(org_id, left_over)

    async def _remove_abandoned_exports(self, org_id: int, now: float) -> None:
        """Delete the partial files of exports that were cut off, before their slots are reused."""
        job_ids = await self._redis.smembers(org_jobs_key(org_id))
        abandoned = [
            job
            for job in await self._get_limited_jobs(org_id, job_ids)
            if job["status"] == JobStatus.PENDING.value and _is_abandoned(job, now)
        ]
        await self._delete_exports(org_id, abandoned)

    async def _delete_exports(self, org_id: int, jobs: list[dict]) -> None:
        """Delete each export, file first; one that cannot be deleted is logged and kept."""
        for job in jobs:
            job_id = job["job_id"]
            try:
                path = resolve_export_file_path(job_id, job.get("format"))
                await asyncio.to_thread(path.unlink, missing_ok=True)
                await self.delete_job(job_id, org_id, job.get("user_id"), job.get("domain"))
            except Exception:
                logger.exception("Could not delete export job {}", job_id)

    async def _get_limited_jobs(self, org_id: int, job_ids: Iterable[str]) -> list[dict]:
        """Return those of the jobs that a limit of the organization may count."""
        return [
            job
            for job in await self.get_jobs(job_ids)
            if job.get("status") in (JobStatus.PENDING.value, JobStatus.COMPLETED.value)
            and job.get("org_id") == str(org_id)
        ]

    async def _update_existing_job(self, job_id: str, mapping: dict) -> bool:
        """Writes `mapping` only if the job hash still exists, atomically: the
        hash is WATCHed, so a delete (manual or the manager's sweep) landing
        between the existence check and the write aborts the write instead of
        recreating the hash with no TTL and an orphaned export file. Returns
        whether the write happened."""
        key = f"{JOB_KEY_PREFIX}{job_id}"

        async def _write_if_present(pipe) -> bool:
            if not await pipe.exists(key):
                return False
            pipe.multi()
            pipe.hset(key, mapping=mapping)
            return True

        return await self._redis.transaction(_write_if_present, key, value_from_callable=True)

    async def record_progress(self, job_id: str) -> bool:
        """Mark a running export as alive, and return whether its job still exists.

        True when Redis cannot answer, so that a short outage does not end an export
        that is still running; `mark_done` checks the record again at the end.
        """
        try:
            return await self._update_existing_job(job_id, {"active_at": time()})
        except RedisError:
            logger.warning("Could not record the progress of export job {}", job_id)
            return True

    async def get_job(self, job_id: str) -> dict | None:
        job = await self._redis.hgetall(f"{JOB_KEY_PREFIX}{job_id}")
        return job or None

    async def get_jobs(self, job_ids: Iterable[str]) -> list[dict]:
        job_ids = list(job_ids)
        if not job_ids:
            return []

        async with self._redis.pipeline(transaction=False) as pipe:
            for job_id in job_ids:
                pipe.hgetall(f"{JOB_KEY_PREFIX}{job_id}")
            results = await pipe.execute()

        return [
            job | {"job_id": job_id} for job_id, job in zip(job_ids, results, strict=True) if job
        ]

    async def get_jobs_by_user(self, domain: str, org_id: int, user_id: int) -> list[dict]:
        key = user_jobs_key(domain, org_id, user_id)
        job_ids = await self._redis.smembers(key)
        jobs = await self.get_jobs(job_ids)
        # The sweep cannot find this index once a job's hash has expired.
        expired_ids = job_ids - {job["job_id"] for job in jobs}
        if expired_ids:
            await self._redis.srem(key, *expired_ids)
        return jobs

    async def delete_job(self, job_id: str, org_id: int, user_id: int, domain: str) -> None:
        async with self._redis.pipeline(transaction=True) as pipe:
            deregister_job(pipe, domain=domain, job_id=job_id, org_id=org_id, user_id=user_id)
            await pipe.execute()

    async def close(self) -> None:
        await self._redis.aclose()
