"""A config's prompt caching setting as every run payload sends it: `true` asks for
Anthropic's automatic caching, `false` or no setting sends nothing."""

import pytest
from ai_models.models import LLMConfig, LLMModel, Provider
from ai_models.services.config_parameters import llm_config_parameters
from tables.services.converter_service import ConverterService

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

EPHEMERAL = {"type": "ephemeral"}


def _claude_config(org, parameters):
    provider = Provider.objects.get_or_create(name="anthropic")[0]
    model = LLMModel.objects.create(name="claude-sonnet-4-5", llm_provider=provider, predefined=True)
    return LLMConfig.objects.create(custom_name="Claude", model=model, org=org, parameters=parameters)


@pytest.mark.parametrize(
    ("stored", "sent"),
    [
        ({"cache_control": True}, {"cache_control": EPHEMERAL, "max_tokens": 1024}),
        ({"cache_control": False}, {"max_tokens": 1024}),
        ({}, {"max_tokens": 1024}),
    ],
    ids=["on", "off", "not-set"],
)
def test_stored_prompt_caching_is_sent_as_automatic_caching_only_when_on(acme, stored, sent):
    config = _claude_config(acme, {**stored, "max_tokens": 1024})

    assert llm_config_parameters(config) == sent


def test_the_run_contract_carries_automatic_caching(acme):
    config = _claude_config(acme, {"cache_control": True})

    config_data = ConverterService().convert_llm_config_data(config)

    assert config_data.parameters["cache_control"] == EPHEMERAL
