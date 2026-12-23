"""Manager's sweeps: one `approval.requests_due` entry per lost resume, and one per request
past its deadline.

Which requests count as lost is SQL, tested against the real database on the Django side
(tests/model_tests/test_session_sweep_queries.py); here the repository is a fake.
"""

import pytest
import pytest_asyncio
from fakeredis import FakeAsyncRedis

from services.redis_service import RedisService
from src.shared.redis_streams import (
    APPROVAL_REQUESTS_DUE_REASON_FIELD,
    APPROVAL_REQUESTS_DUE_REQUEST_ID_FIELD,
    APPROVAL_REQUESTS_DUE_STREAM,
    ApprovalRequestDueReason,
)

RETRY_AFTER_SECONDS = 60


class FakeApprovalRepository:
    """Returns `request_ids` and records the threshold each sweep asked with.

    `expired_ids` are the pending requests past their deadline; which ones those are is the
    SQL's job, tested on the Django side.
    """

    def __init__(self, request_ids: list[int], expired_ids: list[int] | None = None):
        self.request_ids = request_ids
        self.expired_ids = expired_ids or []
        self.asked_with: list[int] = []

    async def find_requests_to_retry(self, retry_after_seconds: int) -> list[int]:
        self.asked_with.append(retry_after_seconds)
        return list(self.request_ids)

    async def find_expired_requests(self) -> list[int]:
        return list(self.expired_ids)


@pytest_asyncio.fixture
async def redis_service():
    service = RedisService(host="unused", port=0)
    service.aioredis_client = FakeAsyncRedis(decode_responses=True)
    yield service
    await service.aioredis_client.aclose()


def _sweep(redis_service, repository):
    from services.approval_sweep_service import ApprovalSweepService

    return ApprovalSweepService(
        redis_service=redis_service,
        approval_repository=repository,
        retry_after_seconds=RETRY_AFTER_SECONDS,
    )


@pytest.mark.asyncio
async def test_each_lost_resume_gets_one_resume_retry_entry(redis_service):
    repository = FakeApprovalRepository([11, 12])

    await _sweep(redis_service, repository).run_resume_retry_sweep()

    entries = await redis_service.aioredis_client.xrange(APPROVAL_REQUESTS_DUE_STREAM)
    assert [fields for _entry_id, fields in entries] == [
        {APPROVAL_REQUESTS_DUE_REQUEST_ID_FIELD: "11", APPROVAL_REQUESTS_DUE_REASON_FIELD: "resume_retry"},
        {APPROVAL_REQUESTS_DUE_REQUEST_ID_FIELD: "12", APPROVAL_REQUESTS_DUE_REASON_FIELD: "resume_retry"},
    ]
    assert repository.asked_with == [RETRY_AFTER_SECONDS]


@pytest.mark.asyncio
async def test_no_lost_resume_adds_nothing(redis_service):
    await _sweep(redis_service, FakeApprovalRepository([])).run_resume_retry_sweep()

    assert await redis_service.aioredis_client.xlen(APPROVAL_REQUESTS_DUE_STREAM) == 0


@pytest.mark.asyncio
async def test_each_overdue_request_gets_one_expired_entry(redis_service):
    # A lost resume waiting at the same time is not the expiry sweep's business.
    repository = FakeApprovalRepository([99], expired_ids=[21, 22])

    await _sweep(redis_service, repository).run_expiry_sweep()

    entries = await redis_service.aioredis_client.xrange(APPROVAL_REQUESTS_DUE_STREAM)
    assert [fields for _entry_id, fields in entries] == [
        {
            APPROVAL_REQUESTS_DUE_REQUEST_ID_FIELD: "21",
            APPROVAL_REQUESTS_DUE_REASON_FIELD: ApprovalRequestDueReason.EXPIRED,
        },
        {
            APPROVAL_REQUESTS_DUE_REQUEST_ID_FIELD: "22",
            APPROVAL_REQUESTS_DUE_REASON_FIELD: ApprovalRequestDueReason.EXPIRED,
        },
    ]


@pytest.mark.asyncio
async def test_no_overdue_request_adds_nothing(redis_service):
    await _sweep(redis_service, FakeApprovalRepository([], expired_ids=[])).run_expiry_sweep()

    assert await redis_service.aioredis_client.xlen(APPROVAL_REQUESTS_DUE_STREAM) == 0
