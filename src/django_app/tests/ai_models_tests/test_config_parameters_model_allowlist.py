"""A run is refused while the organization's model policy does not allow the config's model.

Both run-parameter functions are the one gate every run payload passes, so the refusal
is tested here once for each kind.
"""

import pytest
from ai_models.models import (
    EmbeddingConfig,
    EmbeddingModel,
    LLMConfig,
    LLMModel,
    OrganizationModelPolicy,
    Provider,
)
from ai_models.services.config_parameters import (
    embedding_config_parameters,
    llm_config_parameters,
)
from tables.exceptions import ModelNotAllowedError

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

GPT_41 = {"provider": "openai", "model": "gpt-4.1"}
EMBEDDING_LARGE = {"provider": "openai", "model": "text-embedding-3-large"}


def _llm_config(config_org, model_name="gpt-4o", **model_fields):
    provider = Provider.objects.get_or_create(name="openai")[0]
    model = LLMModel.objects.create(name=model_name, llm_provider=provider, **model_fields)
    return LLMConfig.objects.create(
        custom_name="Blocked LLM", model=model, org=config_org, parameters={"temperature": 0.5}
    )


def _embedding_config(org):
    provider = Provider.objects.get_or_create(name="openai")[0]
    model = EmbeddingModel.objects.create(name="text-embedding-3-small", embedding_provider=provider)
    return EmbeddingConfig.objects.create(custom_name="Blocked embedder", model=model, org=org)


def test_llm_config_parameters_raises_for_blocked_model(acme):
    config = _llm_config(acme)
    OrganizationModelPolicy.objects.create(org=acme, enabled_llm_models=[GPT_41])

    with pytest.raises(ModelNotAllowedError) as refusal:
        llm_config_parameters(config)

    assert refusal.value.detail.code == "model_not_allowed"
    assert str(refusal.value.detail) == (
        "LLM config 'Blocked LLM' uses model 'gpt-4o'. Model is not allowed in this "
        "organization. Choose another model in Settings → AI Models and try again."
    )


def test_embedding_config_parameters_raises_for_blocked_model(acme):
    config = _embedding_config(acme)
    OrganizationModelPolicy.objects.create(org=acme, granted_embedding_models=[EMBEDDING_LARGE])

    with pytest.raises(ModelNotAllowedError) as refusal:
        embedding_config_parameters(config)

    assert refusal.value.detail.code == "model_not_allowed"
    assert str(refusal.value.detail).startswith(
        "Embedding config 'Blocked embedder' uses model 'text-embedding-3-small'. "
        "Model is not allowed in this organization."
    )


def test_custom_model_is_refused_while_custom_models_are_off(acme):
    config = _llm_config(acme, model_name="my-fine-tune", is_custom=True, org=acme)
    OrganizationModelPolicy.objects.create(org=acme, custom_models_allowed=False)

    with pytest.raises(ModelNotAllowedError) as refusal:
        llm_config_parameters(config)

    assert "Custom models are not allowed in this organization." in str(refusal.value.detail)


# litellm sends both names on an OpenAI row to Anthropic, whose model the policy withholds.
@pytest.mark.parametrize("model_name", ["anthropic/claude-haiku-4-5", "claude-haiku-4-5"])
def test_openai_custom_model_routed_to_a_withheld_provider_model_is_refused(acme, model_name):
    config = _llm_config(acme, model_name=model_name, is_custom=True, org=acme)
    OrganizationModelPolicy.objects.create(
        org=acme, granted_llm_models=[GPT_41], enabled_llm_models=[GPT_41], custom_models_allowed=True
    )

    with pytest.raises(ModelNotAllowedError) as refusal:
        llm_config_parameters(config)

    assert refusal.value.detail.code == "model_not_allowed"
    assert "Model is not allowed in this organization." in str(refusal.value.detail)


# No policy row; a row that allows the model; another organization's restrictive row.
@pytest.mark.parametrize("policy_org", [None, "acme", "beta"])
def test_allowed_model_unchanged(acme, beta, policy_org):
    config = _llm_config(acme)
    if policy_org == "acme":
        OrganizationModelPolicy.objects.create(
            org=acme, enabled_llm_models=[{"provider": "openai", "model": "gpt-4o"}]
        )
    elif policy_org == "beta":
        OrganizationModelPolicy.objects.create(org=beta, enabled_llm_models=[])

    assert llm_config_parameters(config) == {"temperature": 0.5}


def _providerless_custom_config(kind, org):
    if kind == "llm":
        model = LLMModel.objects.create(
            name="my-fine-tune", llm_provider=None, is_custom=True, org=org
        )
        return LLMConfig.objects.create(custom_name="Orphan", model=model, org=org)
    model = EmbeddingModel.objects.create(
        name="my-embedder", embedding_provider=None, is_custom=True, org=org
    )
    return EmbeddingConfig.objects.create(custom_name="Orphan", model=model, org=org)


RUN_PARAMETERS = {"llm": llm_config_parameters, "embedding": embedding_config_parameters}


# A deleted provider leaves the model row with no provider; the policy still applies.
@pytest.mark.parametrize("kind", ["llm", "embedding"])
def test_custom_model_without_provider_is_refused_while_custom_models_are_off(acme, kind):
    config = _providerless_custom_config(kind, acme)
    OrganizationModelPolicy.objects.create(org=acme, custom_models_allowed=False)

    with pytest.raises(ModelNotAllowedError):
        RUN_PARAMETERS[kind](config)


@pytest.mark.parametrize("kind", ["llm", "embedding"])
def test_model_without_provider_sends_no_settings_without_a_policy(acme, kind):
    config = _providerless_custom_config(kind, acme)

    assert RUN_PARAMETERS[kind](config) == {}
