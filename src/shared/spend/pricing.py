"""Cost of one LLM call at an LLM config's own token prices."""

from collections.abc import Mapping


def custom_price_cost(usage: dict, prices: Mapping) -> float:
    """Return the USD cost of one call's usage at the config's own token prices.

    Cache reads and cache writes are billed at their own price, or at the input
    price when the config leaves that price unset. Both counts are included in
    ``prompt_tokens``, so only the rest of the prompt is billed at the input price.

    Args:
        usage: Normalized usage: ``prompt_tokens``, ``completion_tokens``,
            ``cached_prompt_tokens`` (cache reads) and ``cache_write_prompt_tokens``.
        prices: ``input_cost_per_token`` and ``output_cost_per_token``, both set,
            and the optional ``cache_read_cost_per_token`` and ``cache_write_cost_per_token``.
    """
    input_price = prices["input_cost_per_token"]
    cache_read_price = prices.get("cache_read_cost_per_token")
    cache_write_price = prices.get("cache_write_cost_per_token")
    cache_read = usage.get("cached_prompt_tokens", 0)
    cache_write = usage.get("cache_write_prompt_tokens", 0)
    uncached_prompt = max(usage.get("prompt_tokens", 0) - cache_read - cache_write, 0)

    return (
        uncached_prompt * input_price
        + cache_read * (input_price if cache_read_price is None else cache_read_price)
        + cache_write * (input_price if cache_write_price is None else cache_write_price)
        + usage.get("completion_tokens", 0) * prices["output_cost_per_token"]
    )
