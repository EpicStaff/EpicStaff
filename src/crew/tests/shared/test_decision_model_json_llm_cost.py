"""
Tests for the cost run_json_llm reports:
the LLM config's own token prices when both are set, litellm's price map otherwise.

Only litellm.acompletion is mocked; it returns a real litellm ModelResponse so the
cost is computed by litellm itself.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import litellm
import pytest
from litellm.llms.anthropic.chat.transformation import AnthropicConfig
from litellm.types.utils import ModelResponse, Usage

from src.shared.models.ai_providers import LLMConfigData, LLMData
from src.shared.decision_models.json_llm import run_json_llm

UNPRICED_MODEL = "epicstaff-test-gateway-model-without-price"
PROMPT = "Classify the following: hello world"


def make_response(model: str, usage: Usage) -> ModelResponse:
    return ModelResponse(
        model=model,
        choices=[{"message": {"role": "assistant", "content": '{"label": "positive"}'}}],
        usage=usage,
    )


@pytest.fixture
def mock_completion():
    with patch("litellm.acompletion", new_callable=AsyncMock) as completion:
        yield completion


@pytest.mark.asyncio
async def test_cost_uses_the_config_prices_when_both_are_set(mock_completion):
    mock_completion.return_value = make_response(
        f"openai/{UNPRICED_MODEL}",
        Usage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
    )
    llm = LLMData(
        provider="openai",
        config=LLMConfigData(
            model=UNPRICED_MODEL, input_cost_per_token=0.001, output_cost_per_token=0.002
        ),
    )

    _result, usage = await run_json_llm(prompt=PROMPT, llm=llm)

    assert usage.total_cost_usd == pytest.approx(100 * 0.001 + 20 * 0.002)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cache_prices", "expected_cost"),
    [
        pytest.param(
            {"cache_read_cost_per_token": 1e-7, "cache_write_cost_per_token": 1.25e-6},
            0.000765,
            id="both-cache-prices",
        ),
        pytest.param({}, 0.0011, id="no-cache-prices-bill-at-input-price"),
        pytest.param({"cache_read_cost_per_token": 1e-7}, 0.00074, id="cache-write-at-input-price"),
    ],
)
async def test_config_prices_charge_cache_reads_and_writes_at_their_own_price_or_the_input_price(
    mock_completion, cache_prices, expected_cost
):
    """1000 prompt tokens (500 plain, 400 cache reads, 100 cache writes) and 50 completion
    tokens, at 1e-6 input and 2e-6 output."""
    anthropic_usage = AnthropicConfig().calculate_usage(
        {
            "input_tokens": 500,
            "output_tokens": 50,
            "cache_read_input_tokens": 400,
            "cache_creation_input_tokens": 100,
        },
        None,
    )
    mock_completion.return_value = make_response(
        "anthropic/claude-3-5-sonnet-20240620", anthropic_usage
    )
    llm = LLMData(
        provider="anthropic",
        config=LLMConfigData(
            model="claude-3-5-sonnet-20240620",
            input_cost_per_token=1e-6,
            output_cost_per_token=2e-6,
            **cache_prices,
        ),
    )

    _result, usage = await run_json_llm(prompt=PROMPT, llm=llm)

    assert usage.cached_prompt_tokens == 400
    assert usage.total_cost_usd == pytest.approx(expected_cost, rel=1e-9)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "prices",
    [{}, {"input_cost_per_token": 0.001}, {"output_cost_per_token": 0.002}],
    ids=["no-prices", "input-only", "output-only"],
)
async def test_cost_falls_back_to_the_price_map_without_both_prices(mock_completion, prices):
    response = make_response(
        "gpt-4o", Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15)
    )
    mock_completion.return_value = response
    llm = LLMData(provider="openai", config=LLMConfigData(model="gpt-4o", **prices))

    _result, usage = await run_json_llm(prompt=PROMPT, llm=llm)

    expected = litellm.completion_cost(completion_response=response)
    assert expected > 0
    assert usage.total_cost_usd == pytest.approx(expected)


@pytest.mark.asyncio
async def test_unpriced_model_without_config_prices_costs_zero(mock_completion):
    mock_completion.return_value = make_response(
        f"openai/{UNPRICED_MODEL}",
        Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )
    llm = LLMData(provider="openai", config=LLMConfigData(model=UNPRICED_MODEL))

    _result, usage = await run_json_llm(prompt=PROMPT, llm=llm)

    assert usage.total_cost_usd == 0.0


@pytest.mark.asyncio
async def test_token_prices_are_not_sent_to_acompletion(mock_completion):
    mock_completion.return_value = make_response(
        f"openai/{UNPRICED_MODEL}",
        Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )
    llm = LLMData(
        provider="openai",
        config=LLMConfigData(
            model=UNPRICED_MODEL,
            input_cost_per_token=0.001,
            output_cost_per_token=0.002,
            cache_read_cost_per_token=0.0001,
            cache_write_cost_per_token=0.00125,
        ),
    )

    await run_json_llm(prompt=PROMPT, llm=llm)

    call_kwargs = mock_completion.call_args.kwargs
    for price_field in (
        "input_cost_per_token",
        "output_cost_per_token",
        "cache_read_cost_per_token",
        "cache_write_cost_per_token",
    ):
        assert price_field not in call_kwargs


@pytest.mark.asyncio
async def test_the_config_prompt_caching_is_sent_to_acompletion(mock_completion):
    mock_completion.return_value = make_response(
        "anthropic/claude-sonnet-4-5",
        Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )
    llm = LLMData(
        provider="anthropic",
        config=LLMConfigData(
            model="claude-sonnet-4-5", parameters={"cache_control": {"type": "ephemeral"}}
        ),
    )

    await run_json_llm(prompt=PROMPT, llm=llm)

    assert mock_completion.call_args.kwargs["cache_control"] == {"type": "ephemeral"}
