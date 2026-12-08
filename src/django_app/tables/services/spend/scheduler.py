"""Run the spend job every 60 s in exactly one web worker per host.

Several web workers on one host share the temp dir, so the one that wins the file lock runs
it. Separate hosts or containers each run their own, which is safe: the job writes absolute
values, and the re-seed after a Redis wipe is claimed in Redis by one of them. Tests call
`run_spend_job` directly; the scheduler never starts in them.
"""

import tempfile
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from django.db import close_old_connections
from django.utils import timezone
from filelock import FileLock, Timeout
from tables.services.redis_service import RedisService
from tables.services.spend.job import run_spend_job
from utils.logger import logger

SPEND_JOB_INTERVAL_SECONDS = 60

# Held for the lifetime of the owner process, so the lock is released only when it exits.
_owner_lock: FileLock | None = None


def _lock_path() -> Path:
    return Path(tempfile.gettempdir()) / "epicstaff_spend_job.lock"


def run_spend_job_tick() -> None:
    """One spend job run; logs and swallows its errors so the scheduler keeps running."""
    close_old_connections()  # a scheduler thread may hold a stale connection
    try:
        run_spend_job(RedisService().redis_client, now=timezone.now())
    except Exception:  # a background job: one failed run must not end the schedule
        logger.exception("Spend job failed")
    finally:
        close_old_connections()


def start_spend_job_if_owner() -> bool:
    """Start the spend job if this process wins the per-host file lock. Returns True if it did."""
    global _owner_lock

    lock = FileLock(str(_lock_path()))
    try:
        lock.acquire(timeout=0)
    except Timeout:
        logger.info("Spend job already owned by another worker on this host.")
        return False

    _owner_lock = lock
    scheduler = BackgroundScheduler(daemon=True)
    scheduler.add_job(
        run_spend_job_tick,
        trigger="interval",
        seconds=SPEND_JOB_INTERVAL_SECONDS,
        id="organization_spend_job",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=SPEND_JOB_INTERVAL_SECONDS,
    )
    scheduler.start()
    logger.info("Scheduled the organisation spend job every {} s", SPEND_JOB_INTERVAL_SECONDS)
    return True
