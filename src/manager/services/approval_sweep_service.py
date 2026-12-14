import asyncio
import contextlib

from helpers.logger import logger
from repositories.approval_repository import ApprovalRepository
from src.shared.redis_streams import (
    APPROVAL_REQUESTS_DUE_REASON_FIELD,
    APPROVAL_REQUESTS_DUE_REQUEST_ID_FIELD,
    APPROVAL_REQUESTS_DUE_STREAM,
    APPROVAL_REQUESTS_DUE_STREAM_MAXLEN,
    ApprovalRequestDueReason,
)

from services.redis_service import RedisService


class ApprovalSweepService:
    """Finds Human approval requests that need django_app to act, and asks it through a stream.

    A resume travels to crew over pub/sub, so it is lost when no crew instance listens at
    that moment. Manager has no ORM and cannot resume a session, so it only detects: one
    `resume_retry` entry per lost resume on `approval.requests_due`, which one django_app
    consumer reads and acts on. A request still due on the next sweep gets another entry;
    django_app counts the attempts and gives up after its limit.
    """

    def __init__(
        self,
        redis_service: RedisService,
        approval_repository: ApprovalRepository,
        retry_after_seconds: int,
        sweep_interval_seconds: float = 15.0,
    ):
        self.redis_service = redis_service
        self.approval_repository = approval_repository
        self.retry_after_seconds = retry_after_seconds
        self.sweep_interval_seconds = sweep_interval_seconds
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        """Start the sweep loop in the background; returns immediately."""
        self._task = asyncio.create_task(self._sweep_loop())
        logger.info("Approval sweep started (every {} s)", self.sweep_interval_seconds)

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _sweep_loop(self) -> None:
        while True:
            try:
                await self.run_resume_retry_sweep()
            except Exception:
                # The database or Redis being briefly unavailable must not stop the
                # sweep for good; the next tick retries.
                logger.exception("Approval sweep failed")
            await asyncio.sleep(self.sweep_interval_seconds)

    async def run_resume_retry_sweep(self) -> None:
        """Add one `resume_retry` entry for each decided request crew never resumed."""
        request_ids = await self.approval_repository.find_requests_to_retry(
            self.retry_after_seconds
        )
        for request_id in request_ids:
            await self.redis_service.async_stream_add(
                APPROVAL_REQUESTS_DUE_STREAM,
                {
                    APPROVAL_REQUESTS_DUE_REQUEST_ID_FIELD: str(request_id),
                    APPROVAL_REQUESTS_DUE_REASON_FIELD: ApprovalRequestDueReason.RESUME_RETRY,
                },
                maxlen=APPROVAL_REQUESTS_DUE_STREAM_MAXLEN,
            )
        if request_ids:
            logger.info("Asked django_app to resume {} session(s) again", len(request_ids))
            logger.debug("Approval requests to resume again: {}", request_ids)
