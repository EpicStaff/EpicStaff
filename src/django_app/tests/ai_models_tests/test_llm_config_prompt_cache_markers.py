"""An LLM config reports whether its model takes Anthropic prompt-cache markers."""

import pytest

from ai_models.models import LLMConfig, LLMModel, Provider
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

LLM_CONFIGS = "/api/llm-configs/"


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    yield api_client


def _config(acme, custom_name: str, provider_name: str | None, model_name: str | None):
    model = None
    if model_name is not None:
        provider = Provider.objects.get_or_create(name=provider_name)[0] if provider_name else None
        model = LLMModel.objects.get_or_create(name=model_name, llm_provider=provider)[0]
    return LLMConfig.objects.create(custom_name=custom_name, model=model, org=acme)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "provider_name, model_name, expected",
    [
        ("anthropic", "claude-sonnet-5-5", True),
        ("openai", "gpt-4o", False),
        # A model whose provider was deleted cannot run at all.
        (None, "claude-sonnet-5-5", False),
        (None, None, False),
    ],
    ids=["claude", "openai", "model-without-provider", "no-model"],
)
def test_config_reports_whether_its_model_takes_cache_markers(
    client, acme, provider_name, model_name, expected
):
    config = _config(acme, "config", provider_name, model_name)

    response = client.get(f"{LLM_CONFIGS}{config.id}/")

    assert response.status_code == 200, response.data
    assert response.data["needs_prompt_cache_markers"] is expected
