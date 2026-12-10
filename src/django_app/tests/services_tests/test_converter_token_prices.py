import pytest

from rbac.models import Organization
from ai_models.models import LLMConfig, LLMModel, Provider
from tables.services.converter_service import ConverterService


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("prices", "expected_in_agent_dump"),
    [
        (
            {"input_cost_per_token": 0.000001, "output_cost_per_token": 0.000004},
            {"input_cost_per_token": 0.000001, "output_cost_per_token": 0.000004},
        ),
        ({}, {}),
    ],
    ids=["priced", "unpriced-left-out"],
)
def test_llm_config_prices_reach_the_agent_only_when_set(prices, expected_in_agent_dump):
    org = Organization.objects.create(name="Org ConverterPrices")
    provider = Provider.objects.get_or_create(name="openai")[0]
    model = LLMModel.objects.create(name="gateway-model", llm_provider=provider)
    config = LLMConfig.objects.create(custom_name="cfg", model=model, org=org, **prices)

    data = ConverterService().convert_llm_config_to_pydantic(config)

    # The agent builds its litellm kwargs from this dump; a null price must not appear.
    dumped = data.config.model_dump(exclude_none=True)
    assert {
        key: dumped[key]
        for key in ("input_cost_per_token", "output_cost_per_token")
        if key in dumped
    } == expected_in_agent_dump
