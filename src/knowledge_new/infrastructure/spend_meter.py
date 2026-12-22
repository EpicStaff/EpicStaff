from redis.asyncio import Redis
from src.shared.models.sessions import TokenUsage
from src.shared.spend import SpendSource, acheck, arecord


class SpendMeter:
    """Charges one request's provider calls to the organisation that sent it.

    `check` goes before each embedding or LLM call, `record` after it. Without an
    organisation nothing is checked, and only a session's own total is recorded.
    """

    def __init__(
        self,
        redis: Redis,
        *,
        org_id: int | None,
        source: SpendSource,
        session_id: int | None = None,
    ):
        self._redis = redis
        self._org_id = org_id
        self._source = source
        self._session_id = session_id

    async def check(self) -> None:
        """Refuse the next call while the organisation is at a spend limit.

        Raises:
            SpendLimitReached: A period's spend is at or above its limit.
        """
        await acheck(self._redis, org_id=self._org_id)

    async def record(
        self, *, prompt_tokens: int, completion_tokens: int = 0, cost_usd: float | None
    ) -> None:
        """Add a call's tokens and cost to the organisation's spend and the session's total.

        An unpriced call (`cost_usd` None) costs nothing; its tokens still count for the session.
        """
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            total_cost_usd=cost_usd or 0.0,
        )
        await arecord(
            self._redis,
            org_id=self._org_id,
            usage=usage,
            source=self._source,
            session_id=self._session_id,
        )
