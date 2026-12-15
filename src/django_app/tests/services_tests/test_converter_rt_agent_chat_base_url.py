"""
`RealtimeAgentChatData.rt_base_url` lets a realtime session point at
a local/self-hosted or proxy OpenAI-compatible endpoint instead of the
hardcoded `api.openai.com` host. It is populated from the active
`OpenAIRealtimeConfig.base_url` at conversion time.

`convert_rt_agent_chat_to_pydantic` (staff `RealtimeAgent`) was removed
along with the `RealtimeAgent` conversion path (`AgentDefinition` is used
instead) -- `convert_rt_agent_definition_chat_to_pydantic`
(`RealtimeAgentDefinition`) is the sole surviving build site, covered below.
"""

import pytest

from agents.models import AgentDefinition, DefaultAgentDefinitionConfig
from ai_models.domain.catalog import Catalog
from ai_models.domain.specs import ModelKind
from ai_models.repository import CatalogRepository
from tests.ai_models_tests.factories import make_model, make_parameter, make_provider
from tables.models.realtime_models import (
    OpenAIRealtimeConfig,
    RealtimeAgentChat,
    RealtimeAgentDefinition,
)
from tables.models.secret_models import Secret
from tables.exceptions import ConfigNeedsReviewError
from tables.services.converter_service import ConverterService
from tables.services.secrets import secret_encryption
from tests.fixtures import *  # noqa: F401,F403 — wikipedia_agent, default_org, etc.


@pytest.fixture
def converter() -> ConverterService:
    return ConverterService()


def _api_key_secret(org, name: str, text: str = "sk-test-key") -> Secret:
    secret = Secret(org=org, name=name)
    secret_encryption.encrypt(text=text).write_to(secret)
    secret.save()
    return secret


def _chat(
    org,
    llm_config,
    name: str,
    base_url: str | None = None,
    default_temperature: float | None = None,
    model_name: str = "gpt-4o-realtime-preview",
) -> RealtimeAgentChat:
    agent_definition = AgentDefinition.objects.create(
        org=org,
        name=name,
        instruction_list=[{"name": "Instruction_1.md", "content": "Be concise and helpful"}],
        llm_config=llm_config,
        default_temperature=default_temperature,
    )
    config = OpenAIRealtimeConfig.objects.create(
        custom_name=name,
        org=org,
        model_name=model_name,
        base_url=base_url,
        api_key_secret=_api_key_secret(org, f"{name}-api-key"),
    )
    return RealtimeAgentChat.objects.create(
        rt_agent_definition=RealtimeAgentDefinition.objects.create(
            agent_definition=agent_definition, openai_config=config
        ),
        connection_key=f"conn-{name}",
        openai_config=config,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "base_url", ["https://my-proxy.internal", None], ids=["override", "default"]
)
def test_convert_rt_agent_definition_chat_to_pydantic_carries_rt_base_url(
    converter, default_org, llm_config, base_url
):
    chat = _chat(default_org, llm_config, "voice-agent-base-url", base_url=base_url)

    data = converter.convert_rt_agent_definition_chat_to_pydantic(chat)

    assert data.rt_base_url == base_url


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("model_name", "expected_prices"),
    [
        (
            # The pinned litellm's price entry for gpt-realtime.
            "gpt-realtime",
            {
                "input_cost_per_token": 4e-06,
                "output_cost_per_token": 1.6e-05,
                "input_cost_per_audio_token": 3.2e-05,
                "output_cost_per_audio_token": 6.4e-05,
                "cache_read_input_token_cost": 4e-07,
                "cache_read_input_audio_token_cost": 4e-07,
            },
        ),
        ("voice-model-litellm-does-not-know", {}),
    ],
    ids=["known-model", "unknown-model"],
)
def test_convert_rt_agent_definition_chat_to_pydantic_carries_the_voice_model_prices(
    converter, default_org, llm_config, model_name, expected_prices
):
    # The realtime service prices each voice response from these, without litellm of its own.
    chat = _chat(default_org, llm_config, "voice-agent-prices", model_name=model_name)

    data = converter.convert_rt_agent_definition_chat_to_pydantic(chat)

    assert data.rt_model_prices == expected_prices


@pytest.mark.django_db
def test_convert_rt_agent_definition_chat_to_pydantic_carries_rt_agent_definition_id(
    converter, default_org, llm_config
):
    # The realtime service names the remote ElevenLabs agent after this id, so two
    # configurations must reach it with different ids.
    chat = _chat(default_org, llm_config, "voice-agent-id")

    data = converter.convert_rt_agent_definition_chat_to_pydantic(chat)

    assert data.rt_agent_definition_id == chat.rt_agent_definition.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("has_llm_config", "llm_config_temperature", "agent_temperature", "expected_temperature"),
    [
        (True, 0.0, 1.2, 0.0),
        (True, None, 1.2, 1.2),
        (False, None, 1.2, 1.2),
        (True, None, None, 0.4),
    ],
    ids=[
        "llm-config-wins-even-at-zero",
        "llm-config-unset",
        "no-llm-config",
        "nothing-set-uses-system-default",
    ],
)
def test_convert_rt_agent_definition_chat_to_pydantic_takes_temperature_from_llm_config(
    converter,
    default_org,
    llm_config,
    has_llm_config,
    llm_config_temperature,
    agent_temperature,
    expected_temperature,
):
    DefaultAgentDefinitionConfig.objects.update_or_create(
        pk=1, defaults={"default_temperature": 0.4}
    )
    if has_llm_config:
        llm_config.parameters = (
            {} if llm_config_temperature is None else {"temperature": llm_config_temperature}
        )
        llm_config.save()
    chat = _chat(
        default_org,
        llm_config if has_llm_config else None,
        "voice-agent-temperature",
        default_temperature=agent_temperature,
    )

    data = converter.convert_rt_agent_definition_chat_to_pydantic(chat)

    assert data.temperature == expected_temperature


@pytest.mark.django_db
def test_convert_rt_agent_definition_chat_to_pydantic_refuses_a_temperature_the_model_does_not_take(
    converter, default_org, llm_config, monkeypatch
):
    # A catalog update took temperature away from the model after the config stored it.
    repository = CatalogRepository(
        Catalog(
            litellm_version="1.108.1",
            parameters={"max_tokens": make_parameter("max_tokens", value_type="integer")},
            providers={"openai": make_provider()},
            models={
                ModelKind.LLM: {
                    "openai": {"gpt-4o": make_model(name="gpt-4o", parameter_names=("max_tokens",))}
                }
            },
        )
    )
    monkeypatch.setattr(CatalogRepository, "default", classmethod(lambda cls: repository))
    llm_config.parameters = {"temperature": 0.3}
    llm_config.save()
    chat = _chat(
        default_org, llm_config, "voice-agent-stale-temperature", default_temperature=1.2
    )

    with pytest.raises(ConfigNeedsReviewError) as refusal:
        converter.convert_rt_agent_definition_chat_to_pydantic(chat)

    (problem,) = refusal.value.problems
    assert problem.startswith("temperature:")


@pytest.mark.django_db
def test_agent_temperature_read_gives_model_not_allowed(converter, default_org, llm_config):
    from ai_models.models import OrganizationModelPolicy
    from tables.exceptions import ModelNotAllowedError

    # Only the temperature is read from the LLM config here; the refusal is the run's.
    OrganizationModelPolicy.objects.create(org=default_org, enabled_llm_models=[])
    agent_definition = AgentDefinition.objects.create(
        org=default_org,
        name="voice-agent-blocked-model",
        instruction_list=[{"name": "Instruction_1.md", "content": "Be concise and helpful"}],
        llm_config=llm_config,
    )
    config = OpenAIRealtimeConfig.objects.create(
        custom_name="openai-cfg-def-blocked-model",
        org=default_org,
        model_name="gpt-4o-realtime-preview",
        api_key_secret=_api_key_secret(default_org, "openai-cfg-def-blocked-model-key"),
    )
    chat = RealtimeAgentChat.objects.create(
        rt_agent_definition=RealtimeAgentDefinition.objects.create(
            agent_definition=agent_definition, openai_config=config
        ),
        connection_key="conn-def-blocked-model",
        openai_config=config,
    )

    with pytest.raises(ModelNotAllowedError) as refusal:
        converter.convert_rt_agent_definition_chat_to_pydantic(chat)

    assert str(refusal.value.detail) == (
        f"LLM config '{llm_config.custom_name}' uses model 'gpt-4o'. Model is not allowed in "
        "this organization. Choose another model in Settings → AI Models and try again."
    )
