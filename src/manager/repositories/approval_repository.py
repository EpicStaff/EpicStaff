from db.config import AsyncSessionLocal
from sqlalchemy import text
from src.shared.session_sweep_queries import EXPIRED_REQUESTS_SQL, REQUESTS_TO_RETRY_SQL


class ApprovalRepository:
    """Read-only queries on Human approval requests; django_app does every write."""

    def __init__(self, session_factory=None):
        self.session_factory = session_factory or AsyncSessionLocal

    async def find_requests_to_retry(self, retry_after_seconds: int) -> list[int]:
        """Return ids of decided requests whose session is still `pending` too long after.

        "Too long" grows with the request's resume attempts: the k-th retry waits k times
        `retry_after_seconds` after the previous one (see `REQUESTS_TO_RETRY_SQL`).

        Those are resumes crew never received (see `REQUESTS_TO_RETRY_SQL`). Database errors
        propagate so the caller can retry later.
        """
        async with self.session_factory() as session:
            result = await session.execute(
                text(REQUESTS_TO_RETRY_SQL), {"retry_after_seconds": retry_after_seconds}
            )
            return list(result.scalars().all())

    async def find_expired_requests(self) -> list[int]:
        """Return ids of `pending` requests past their deadline, in id order.

        Database errors propagate so the caller can retry later.
        """
        async with self.session_factory() as session:
            result = await session.execute(text(EXPIRED_REQUESTS_SQL))
            return list(result.scalars().all())
