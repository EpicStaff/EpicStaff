"""Periodic request for django_app's check of incomplete multipart uploads.

``request_incomplete_upload_check`` takes its Redis service as an argument and knows nothing
about APScheduler; ``IncompleteUploadCheckService`` is only the APScheduler wiring around it.
"""

from datetime import UTC, datetime, timedelta, tzinfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from helpers.logger import logger
from src.shared.redis_streams import (
    INCOMPLETE_UPLOAD_CHECK_REQUESTED_AT_FIELD,
    INCOMPLETE_UPLOAD_CHECK_STREAM,
    INCOMPLETE_UPLOAD_CHECK_STREAM_MAXLEN,
)

from services.redis_service import RedisService

INCOMPLETE_UPLOAD_CHECK_INTERVAL = timedelta(minutes=5)


async def request_incomplete_upload_check(redis_service: RedisService) -> None:
    """Add one incomplete-upload check request to its Redis stream.

    Manager has no ORM or object-storage access, so it only asks; one django_app consumer
    reads the request through a consumer group and runs the check, so the check runs once
    per deployment however many django_app containers there are. Safe to call any number of
    times: the check is idempotent and the stream is capped.

    Raises whatever the Redis call raises; ``IncompleteUploadCheckService`` logs it instead
    to keep its scheduler running.
    """
    await redis_service.async_stream_add(
        INCOMPLETE_UPLOAD_CHECK_STREAM,
        {INCOMPLETE_UPLOAD_CHECK_REQUESTED_AT_FIELD: datetime.now(UTC).isoformat()},
        maxlen=INCOMPLETE_UPLOAD_CHECK_STREAM_MAXLEN,
    )
    logger.info("IncompleteUploadCheck: check requested")


class IncompleteUploadCheckService:
    """Call ``request_incomplete_upload_check`` on a fixed interval with APScheduler."""

    def __init__(
        self,
        redis_service: RedisService,
        timezone: tzinfo,
        interval: timedelta = INCOMPLETE_UPLOAD_CHECK_INTERVAL,
    ):
        self.redis_service = redis_service
        self.scheduler = AsyncIOScheduler(timezone=timezone)
        self._trigger = IntervalTrigger(seconds=interval.total_seconds(), timezone=timezone)

    async def start(self) -> None:
        """Schedule the periodic check request; nothing is requested until the first fire."""
        self.scheduler.add_job(
            func=self._request_check_logging_errors,
            trigger=self._trigger,
            id="incomplete_upload_check",
            name="IncompleteUploadCheck",
            replace_existing=True,
            max_instances=1,
            # A fire delayed past one interval is dropped; the next one checks anyway.
            misfire_grace_time=int(self._trigger.interval.total_seconds()),
            coalesce=True,
        )
        self.scheduler.start()
        logger.info("IncompleteUploadCheckService scheduled (every {}).", self._trigger.interval)

    async def _request_check_logging_errors(self) -> None:
        # APScheduler would catch the error too, but log it through stdlib logging, which
        # bypasses loguru; log it here instead. The next fire retries.
        try:
            await request_incomplete_upload_check(self.redis_service)
        except Exception:
            logger.exception("IncompleteUploadCheck: failed to request check")

    def stop(self) -> None:
        """Stop the scheduler without waiting for a running job."""
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
