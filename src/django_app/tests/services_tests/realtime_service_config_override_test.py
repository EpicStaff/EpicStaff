"""Unit tests for RealtimeService's config-override whitelist.

Follow-up to the org_id fail-closed guard investigation: the
`config` dict (from `InitRealtimeSerializer.config`, a bare `DictField`) used
to be `setattr`'d onto the already pydantic-validated `RealtimeAgentChatData`
for ANY key matching a field name via `hasattr` -- with zero type/value
checking, bypassing pydantic entirely. These tests pin down the fixed
`_apply_config_overrides` behavior: only the whitelisted audio-format keys
are applied; anything else (including sensitive fields like `org_id` or
`rt_api_key`) is ignored rather than silently overwritten.

Also: a voice chat that would use a configuration in the recycle bin is refused, and leaves no
chat row behind.
"""

import pytest
from agents.models import (
    AgentDefaultSurface,
    AgentDefinition,
    Surface,
    SurfaceKnowledge,
    SurfaceNaiveSearchConfig,
    SurfacePlace,
)
from knowledge.models import BaseRagType, NaiveRag, SourceCollection
from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
    RealtimeAgentChat,
    RealtimeAgentDefinition,
)
from realtime.services.realtime_service import RealtimeService, _apply_config_overrides
from rest_framework.exceptions import APIException
from src.shared.models import RealtimeAgentChatData
from tables.services.secrets import secret_service

from tests.knowledge_index import index_naive_rag


def _make_chat_data(**overrides) -> RealtimeAgentChatData:
    """Minimal valid RealtimeAgentChatData for override testing."""
    defaults = dict(
        role="assistant",
        goal="assist user",
        backstory="helpful assistant",
        org_id=1,
        knowledge_collection_id=None,
        llm=None,
        rt_model_name="test-model",
        temperature=0.5,
        memory=True,
        connection_key="conn-key-1",
        wake_word="wake",
        stop_prompt="stop",
        language="en",
        voice_recognition_prompt="say something",
        voice="voice1",
        input_audio_format="pcm16",
        output_audio_format="pcm16",
    )
    defaults.update(overrides)
    return RealtimeAgentChatData(**defaults)


@pytest.mark.parametrize(
    ("field", "attempted"),
    [
        ("org_id", 999),
        ("rt_api_key_secret_id", 99),
        ("rt_api_key", "attacker-supplied-key"),
    ],
)
def test_sensitive_field_cannot_be_overridden(field, attempted):
    """A client-controlled config key naming a sensitive field must not overwrite it."""
    data = _make_chat_data(rt_api_key_secret_id=11)
    before = getattr(data, field)

    _apply_config_overrides(data, {field: attempted})

    assert getattr(data, field) == before


def test_only_whitelisted_audio_format_keys_are_applied():
    data = _make_chat_data(input_audio_format="pcm16", output_audio_format="pcm16")

    _apply_config_overrides(
        data,
        {
            "input_audio_format": "g711_ulaw",
            "output_audio_format": "g711_ulaw",
            "org_id": 999,
            "tools": ["x"],
        },
    )

    assert data.input_audio_format == "g711_ulaw"
    assert data.output_audio_format == "g711_ulaw"
    assert data.org_id == 1
    assert data.tools == []


VOICE_CONFIGS = {
    "openai_config": (OpenAIRealtimeConfig, "OpenAI voice"),
    "elevenlabs_config": (ElevenLabsRealtimeConfig, "ElevenLabs voice"),
    "gemini_config": (GeminiRealtimeConfig, "Gemini voice"),
}


def _voice_agent(org, llm_config, voice_field) -> RealtimeAgentDefinition:
    """A voice agent on its own LLM config and one named "Voice", ready to start a chat."""
    config_model, _ = VOICE_CONFIGS[voice_field]
    voice_config = config_model.objects.create(
        org=org,
        custom_name="Voice",
        model_name="voice-model",
        api_key_secret=secret_service.create(text="sk-voice", org=org, name="VOICE_KEY"),
    )
    agent = AgentDefinition.objects.create(org=org, name="voice agent", llm_config=llm_config)
    return RealtimeAgentDefinition.objects.create(
        agent_definition=agent, **{voice_field: voice_config}
    )


def _start_chat(voice_agent):
    return RealtimeService().init_realtime_agent_definition(
        agent_definition_id=voice_agent.pk, config={}, org_id=voice_agent.agent_definition.org_id
    )


def _assert_refused_and_no_chat_left(voice_agent, redis_client_mock, message_start):
    with pytest.raises(APIException) as refusal:
        _start_chat(voice_agent)

    assert (refusal.value.status_code, refusal.value.get_codes()) == (400, "config_in_recycle_bin")
    assert str(refusal.value.detail) == (
        f"{message_start} is in the recycle bin. Restore it from the Recycle Bin or choose "
        "another one, and try again."
    )
    assert not RealtimeAgentChat.objects.exists()
    redis_client_mock.publish.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize("voice_field", VOICE_CONFIGS)
def test_a_chat_on_a_binned_voice_config_is_refused(
    default_org, llm_config, redis_client_mock, voice_field
):
    voice_agent = _voice_agent(default_org, llm_config, voice_field)
    getattr(voice_agent, voice_field).delete()

    _, kind = VOICE_CONFIGS[voice_field]
    _assert_refused_and_no_chat_left(voice_agent, redis_client_mock, f"{kind} config 'Voice'")


@pytest.mark.django_db
def test_a_chat_of_an_agent_on_a_binned_llm_is_refused(default_org, llm_config, redis_client_mock):
    voice_agent = _voice_agent(default_org, llm_config, "openai_config")
    llm_config.delete()

    _assert_refused_and_no_chat_left(
        voice_agent, redis_client_mock, f"LLM config '{llm_config.custom_name}'"
    )


@pytest.mark.django_db
def test_a_chat_that_searches_a_collection_on_a_binned_embedder_is_refused(
    default_org, llm_config, embedding_config, redis_client_mock
):
    voice_agent = _voice_agent(default_org, llm_config, "openai_config")
    collection = SourceCollection.objects.create(collection_name="Docs", org=default_org)
    base = BaseRagType.objects.create(source_collection=collection, rag_type="naive")
    index_naive_rag(
        NaiveRag.objects.create(
            base_rag_type=base,
            embedder=embedding_config,
            rag_status=NaiveRag.NaiveRagStatus.COMPLETED,
        )
    )
    surface = Surface.objects.create(org=default_org, name="Docs surface")
    knowledge = SurfaceKnowledge.objects.create(surface=surface, collection=collection)
    SurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)
    AgentDefaultSurface.objects.create(
        agent_definition=voice_agent.agent_definition, surface=surface, place=SurfacePlace.REALTIME
    )
    embedding_config.delete()

    _assert_refused_and_no_chat_left(
        voice_agent, redis_client_mock, f"Embedding config '{embedding_config.custom_name}'"
    )
