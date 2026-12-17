"""Prompt caching is an LLM config setting (`parameters.cache_control`): stored where the
model offers it, refused like any other setting where it does not."""

import pytest
from ai_models.models import LLMConfig, LLMModel, Provider

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

CONFIGS = "/api/llm-configs/"


def _builtin(provider_name, name):
    provider = Provider.objects.get_or_create(name=provider_name)[0]
    return LLMModel.objects.create(name=name, llm_provider=provider, predefined=True)


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return api_client


def _create(client, model):
    return client.post(
        CONFIGS,
        {"custom_name": "cached", "model": model.id, "parameters": {"cache_control": True}},
        format="json",
    )


def test_a_claude_config_stores_prompt_caching(client):
    response = _create(client, _builtin("anthropic", "claude-sonnet-4-5"))

    assert response.status_code == 201, response.data
    assert response.data["parameters"]["cache_control"] is True
    assert LLMConfig.objects.get(id=response.data["id"]).parameters["cache_control"] is True


def test_prompt_caching_on_a_model_that_does_not_offer_it_is_refused(client):
    response = _create(client, _builtin("openai", "gpt-4o"))

    assert response.status_code == 400
    assert [error["attr"] for error in response.data["errors"]] == ["parameters.cache_control"]
    assert not LLMConfig.objects.exists()
