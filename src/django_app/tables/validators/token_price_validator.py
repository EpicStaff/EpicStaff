from rest_framework import serializers


def validate_token_prices_set_together(
    input_cost_per_token: float | None, output_cost_per_token: float | None
) -> None:
    """Require an LLM config's prompt and completion prices to be both set or both null.

    Cost uses the config's own prices only when it has both; with one of them the
    config would silently fall back to litellm's price map, so a half-set pair is
    rejected instead. The error is reported on the price that is missing.
    """
    if (input_cost_per_token is None) == (output_cost_per_token is None):
        return
    missing_field = (
        "input_cost_per_token" if input_cost_per_token is None else "output_cost_per_token"
    )
    raise serializers.ValidationError(
        {missing_field: "Set both token prices, or leave both empty."}
    )


def validate_cache_prices_need_base_prices(
    input_cost_per_token: float | None,
    output_cost_per_token: float | None,
    cache_read_cost_per_token: float | None,
    cache_write_cost_per_token: float | None,
) -> None:
    """Allow cache prices only on a config that has both of its own token prices.

    Without the base prices cost comes from litellm's price map, where a cache price
    would be ignored. The error is reported on the first cache price that is set.
    """
    if input_cost_per_token is not None and output_cost_per_token is not None:
        return
    cache_prices = {
        "cache_read_cost_per_token": cache_read_cost_per_token,
        "cache_write_cost_per_token": cache_write_cost_per_token,
    }
    for field, price in cache_prices.items():
        if price is not None:
            raise serializers.ValidationError(
                {field: "Set the input and output token prices before a cache price."}
            )
