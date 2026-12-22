from db.config import AsyncSessionLocal
from helpers.logger import logger
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from src.shared.session_sweep_queries import OVERDUE_SESSION_IDS_SQL


class SessionRepository:
    def __init__(self, session_factory=None):
        """
        Initialize with optional session factory.
        """
        self.session_factory = session_factory or AsyncSessionLocal

    async def _execute_with_session(self, operation):
        async with self.session_factory() as session:
            try:
                result = await operation(session)
                await session.commit()
                return result
            except SQLAlchemyError as e:
                await session.rollback()
                logger.error(f"DB error: {e}")
                raise
            except Exception as e:
                await session.rollback()
                logger.error(f"Unexpected error: {e}")
                raise

    async def get_overdue_session_ids(self) -> list[int]:
        """Return ids of running or pending sessions whose time_to_live has elapsed.

        A session is overdue when more than time_to_live - time_to_live_used seconds have
        passed since status_updated_at, which django_app sets on every status change;
        time_to_live_used holds the seconds the session ran before its last pause for
        approval. time_to_live = 0 means the session never expires. A session waiting for
        approval is never overdue (see `OVERDUE_SESSION_IDS_SQL`). Database errors propagate
        so the caller can retry later.
        """

        async def operation(session: AsyncSession) -> list[int]:
            result = await session.execute(text(OVERDUE_SESSION_IDS_SQL))
            return list(result.scalars().all())

        return await self._execute_with_session(operation)
