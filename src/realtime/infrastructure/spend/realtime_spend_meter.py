"""Voice call spend: realtime usage priced and kept in the shared spend ledger."""

import importlib.util
import json
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from pathlib import Path

from domain.models.realtime_usage import RealtimeUsage
from loguru import logger
from src.shared.models import TokenUsage
from src.shared.spend import SpendSource, acheck, arecord

from infrastructure.messaging.redis_service import RedisService

SPEND_LIMIT_CLOSE_CODE = 4429
SPEND_LIMIT_CLOSE_REASON = "spend_limit_reached"

_COST_QUANTUM = Decimal("0.000001")


@cache
def _litellm_price_list() -> dict:
    # The price list bundled with the pinned litellm, read from its file: importing
    # litellm, which `importlib.resources` would do, costs seconds and, without
    # LITELLM_LOCAL_MODEL_COST_MAP, fetches a newer list over the network.
    package_dir = Path(importlib.util.find_spec("litellm").origin).parent
    price_file = package_dir / "model_prices_and_context_window_backup.json"
    return json.loads(price_file.read_text())


def warm_price_list() -> None:
    """Load litellm's price list now, so the first voice response is not priced on a cold cache."""
    _litellm_price_list()


def _price(prices: Mapping, *names: str) -> Decimal:
    """Return the first of the named per-token prices the model has, or 0."""
    for name in names:
        if prices.get(name) is not None:
            return Decimal(str(prices[name]))
    return Decimal(0)


def realtime_cost_usd(provider: str, model: str, usage: RealtimeUsage) -> Decimal:
    """Return the USD cost of one response at litellm's prices for the voice model.

    Audio tokens use the model's audio prices and cached tokens its cache-read prices,
    each falling back to the plain text price when the model has none. A model missing
    from the price list costs 0.
    """
    price_list = _litellm_price_list()
    prices = price_list.get(model) or price_list.get(f"{provider}/{model}")
    if prices is None:
        logger.warning("No litellm price for realtime model {}/{}; counting $0", provider, model)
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

    async def record(self, *, org_id: int, provider: str, model: str, usage: RealtimeUsage) -> None:
        """Add one response's priced usage to the organisation's ``realtime`` spend."""
        cost_usd = realtime_cost_usd(provider, model, usage)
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
