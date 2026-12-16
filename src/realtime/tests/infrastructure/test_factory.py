"""RealtimeAgentClientFactory picks the provider adapter and configures it.

The real adapters are built (constructing one does not connect); only external APIs
are replaced: Gemini's SDK client, the provider websockets, and the ElevenLabs REST API
(`FakeElevenLabs`) where a test provisions a real agent.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import websockets

from infrastructure.providers.elevenlabs import elevenlabs_realtime_agent_client as elevenlabs_client_module
from infrastructure.providers.elevenlabs.elevenlabs_agent_provisioner import (
    ElevenLabsAgentProvisioner,
)
from infrastructure.providers.elevenlabs.elevenlabs_realtime_agent_client import (
    ElevenLabsRealtimeAgentClient,
)
from infrastructure.providers.factory import RealtimeAgentClientFactory
from infrastructure.providers.gemini.gemini_realtime_agent_client import GeminiRealtimeAgentClient
from infrastructure.providers.openai.openai_realtime_agent_client import OpenaiRealtimeAgentClient
from src.shared.models import RealtimeAgentChatData
from tests.conftest import OTHER_TRANSPORT_KEY, TRANSPORT_CRYPTOGRAPHER, seal
from tests.infrastructure.providers.elevenlabs_fakes import FakeConvaiSocket
from utils.transport_secrets import SecretDecryptionError

PLAINTEXT_API_KEY = "sk-provider-plaintext"


def _make_config(**overrides) -> RealtimeAgentChatData:
    defaults = dict(
        connection_key="test_key",
        org_id=1,
        rt_api_key=seal(PLAINTEXT_API_KEY),
        rt_model_name="gpt-4o-realtime-preview",
        rt_provider="openai",
        wake_word=None,
        voice="alloy",
        temperature=0.7,
        language="en",
        goal="help",
        backstory="assistant",
        role="assistant",
        knowledge_collection_id=None,
        memory=False,
        stop_prompt=None,
        voice_recognition_prompt=None,
        input_audio_format="pcm16",
        output_audio_format="pcm16",
        tools=[],
        llm=None,
    )
    defaults.update(overrides)
    return RealtimeAgentChatData(**defaults)


@pytest.fixture(autouse=True)
def gemini_sdk():
    with patch("infrastructure.providers.gemini.gemini_realtime_agent_client.genai"):
        yield


def _create(config: RealtimeAgentChatData, is_twilio: bool = False, provisioner=None):
    factory = RealtimeAgentClientFactory(
        elevenlabs_agent_provisioner=provisioner or MagicMock(spec=ElevenLabsAgentProvisioner),
        transport_cryptographer=TRANSPORT_CRYPTOGRAPHER,
    )
    return factory.create(
        config=config,
        rt_tools=[],
        instructions="hi",
        tool_manager_service=MagicMock(),
        on_server_event=AsyncMock(),
        is_twilio=is_twilio,
    )


@pytest.mark.parametrize(
    ("provider", "expected_class"),
    [
        ("openai", OpenaiRealtimeAgentClient),
        ("unknown_provider", OpenaiRealtimeAgentClient),
        ("elevenlabs", ElevenLabsRealtimeAgentClient),
        ("gemini", GeminiRealtimeAgentClient),
    ],
)
@pytest.mark.parametrize("is_twilio", [True, False], ids=["twilio", "browser"])
def test_provider_selects_the_adapter_and_carries_caller_identity(provider, expected_class, is_twilio):
    client = _create(_make_config(rt_provider=provider, org_id=7, user_id=101), is_twilio=is_twilio)

    assert type(client) is expected_class
    # Tools run org-scoped calls on behalf of this caller.
    assert (client.org_id, client.user_id) == (7, 101)
    assert client.is_twilio is is_twilio


@pytest.mark.parametrize(
    ("is_twilio", "expected_format"), [(True, "g711_ulaw"), (False, "pcm16")], ids=["twilio", "browser"]
)
def test_openai_audio_format_is_forced_to_mulaw_for_twilio(is_twilio, expected_format):
    client = _create(_make_config(input_audio_format="pcm16", output_audio_format="pcm16"), is_twilio=is_twilio)

    assert (client.input_audio_format, client.output_audio_format) == (expected_format, expected_format)


@pytest.mark.parametrize(
    ("rt_base_url", "expected_ws_url"),
    [("https://my-proxy.internal", "wss://my-proxy.internal/v1/realtime"), (None, "wss://api.openai.com/v1/realtime")],
    ids=["proxy", "default"],
)
def test_openai_connects_to_the_configured_base_url(rt_base_url, expected_ws_url):
    assert _create(_make_config(rt_base_url=rt_base_url)).base_url == expected_ws_url


def test_elevenlabs_gets_its_agent_definition_and_default_llm():
    client = _create(_make_config(rt_provider="elevenlabs", rt_agent_definition_id=17))

    assert client.rt_agent_definition_id == 17
    assert client.llm_model == "gemini-2.5-flash"


# Twilio voice calls build their client through the same factory call; is_twilio changes
# only the audio format, so one browser session covers the model for both.
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("transcript_model_name", "expected_model"),
    [("gpt-4o-transcribe", "gpt-4o-transcribe"), (None, "gpt-4o-mini-transcribe")],
    ids=["configured", "unset"],
)
async def test_openai_session_transcribes_with_the_configurations_transcription_model(
    transcript_model_name, expected_model
):
    client = _create(_make_config(transcript_model_name=transcript_model_name))
    client.send_server = AsyncMock()

    await client.update_session(config={})

    (session_update,) = [call.args[0] for call in client.send_server.await_args_list]
    assert session_update["session"]["audio"]["input"]["transcription"] == {"model": expected_model}


@pytest.mark.asyncio
@pytest.mark.parametrize("stale_agent", [False, True], ids=["fresh", "stale-agent-reprovisioned"])
async def test_elevenlabs_agent_is_provisioned_with_the_configurations_model(
    provisioner, fake_api, monkeypatch, stale_agent
):
    handshakes: list[str] = []

    async def connect(url, extra_headers):
        handshakes.append(url)
        if stale_agent and len(handshakes) == 1:
            # The agent was deleted on ElevenLabs' side; the client re-provisions it.
            fake_api.agents.clear()
            raise websockets.exceptions.InvalidHandshake("HTTP 404")
        return FakeConvaiSocket()

    monkeypatch.setattr(elevenlabs_client_module.websockets, "connect", connect)
    config = _make_config(
        rt_provider="elevenlabs", rt_model_name="eleven_multilingual_v2", language="en", rt_agent_definition_id=17
    )
    client = _create(config, provisioner=provisioner)

    await client.connect()

    assert len(handshakes) == (2 if stale_agent else 1)
    assert fake_api.tts_model_of(client.agent_id) == "eleven_multilingual_v2"


def test_gemini_gets_the_configured_model():
    client = _create(_make_config(rt_provider="gemini", rt_model_name="gemini-3.1-flash-live-preview"))

    assert client.model == "gemini-3.1-flash-live-preview"


@pytest.mark.parametrize("provider", ["gemini", "elevenlabs"])
@pytest.mark.parametrize("temperature", [0.0, 1.3, None], ids=["zero", "set", "unset"])
def test_the_configured_temperature_reaches_the_adapter_unchanged(provider, temperature):
    client = _create(_make_config(rt_provider=provider, temperature=temperature))

    assert client.temperature == temperature


@pytest.mark.parametrize("provider", ["openai", "elevenlabs", "gemini"])
def test_the_provider_gets_the_decrypted_api_key(provider):
    assert _create(_make_config(rt_provider=provider)).api_key == PLAINTEXT_API_KEY


def test_an_unset_api_key_stays_unset():
    assert _create(_make_config(rt_api_key=None)).api_key is None


@pytest.mark.parametrize(
    "rt_api_key",
    [PLAINTEXT_API_KEY, seal(PLAINTEXT_API_KEY, key=OTHER_TRANSPORT_KEY)],
    ids=["unsealed", "sealed-under-another-key"],
)
def test_an_undecryptable_api_key_fails_naming_the_field_only(rt_api_key):
    with pytest.raises(SecretDecryptionError) as failure:
        _create(_make_config(rt_api_key=rt_api_key))

    assert str(failure.value) == "rt_api_key could not be decrypted"
    assert PLAINTEXT_API_KEY not in str(failure.value)
