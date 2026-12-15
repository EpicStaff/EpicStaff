"""Voice call spend: realtime usage priced and kept in the shared spend ledger."""

from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal

from domain.models.realtime_usage import RealtimeUsage
from loguru import logger
from src.shared.models import TokenUsage
from src.shared.spend import SpendSource, acheck, arecord

from infrastructure.messaging.redis_service import RedisService

SPEND_LIMIT_CLOSE_CODE = 4429
SPEND_LIMIT_CLOSE_REASON = "spend_limit_reached"

_COST_QUANTUM = Decimal("0.000001")


def _price(prices: Mapping, *names: str) -> Decimal:
    """Return the first of the named per-token prices the model has, or 0."""
    for name in names:
        if prices.get(name) is not None:
            return Decimal(str(prices[name]))
    return Decimal(0)


def realtime_cost_usd(prices: Mapping[str, float], usage: RealtimeUsage) -> Decimal:
    """Return the USD cost of one response at the voice model's per-token prices.

    Audio tokens use the model's audio prices and cached tokens its cache-read prices,
    each falling back to the plain text price when the model has none. Empty prices,
    which Django sends for a model litellm does not know, cost 0.
    """
    if not prices:
        logger.warning("No prices for the realtime model in the session data; counting $0")
        return Decimal(0)

    text_input = ("input_cost_per_token",)
    audio_input = ("input_cost_per_audio_token", *text_input)
    cached_text_input = ("cache_read_input_token_cost", *text_input)
    cached_audio_input = ("cache_read_input_audio_token_cost", *cached_text_input)
    text_output = ("output_cost_per_token",)
    audio_output = ("output_cost_per_audio_token", *text_output)

    cost = (
        usage.text_input_tokens * _price(prices, *text_input)
        + usage.audio_input_tokens * _price(prices, *audio_input)
        + usage.cached_text_input_tokens * _price(prices, *cached_text_input)
        + usage.cached_audio_input_tokens * _price(prices, *cached_audio_input)
        + usage.text_output_tokens * _price(prices, *text_output)
        + usage.audio_output_tokens * _price(prices, *audio_output)
    )
    return cost.quantize(_COST_QUANTUM, ROUND_HALF_UP)


class RealtimeSpendMeter:
    """Checks the organisation's spend limits and records voice call usage against them.

    Uses the service's shared Redis client. Like the ledger, it never breaks the call on
    a Redis failure: ``check`` then allows and ``record`` drops the usage.
    """

    def __init__(self, redis_service: RedisService):
        self._redis_service = redis_service

    async def check(self, *, org_id: int) -> None:
        """Raise ``SpendLimitReached`` when the organisation is at one of its limits."""
        await self._redis_service.connect()
        await acheck(self._redis_service.aioredis_client, org_id=org_id)

    async def record(
        self, *, org_id: int, prices: Mapping[str, float], usage: RealtimeUsage
    ) -> None:
        """Add one response's usage, priced at ``prices``, to the organisation's ``realtime`` spend."""
        cost_usd = realtime_cost_usd(prices, usage)
        await self._redis_service.connect()
        await arecord(
            self._redis_service.aioredis_client,
            org_id=org_id,
            usage=TokenUsage(
                prompt_tokens=usage.input_tokens,
                completion_tokens=usage.output_tokens,
                total_tokens=usage.input_tokens + usage.output_tokens,
                successful_requests=1,
                cached_prompt_tokens=usage.cached_input_tokens,
                total_cost_usd=float(cost_usd),
            ),
            source=SpendSource.REALTIME,
        )
