from collections.abc import Awaitable, Callable

from application.tool_manager_service import ToolManagerService
from domain.models.realtime_tool import RealtimeTool
from domain.models.realtime_usage import RealtimeUsage
from domain.ports.i_realtime_agent_client import IRealtimeAgentClient
from foundation.cryptographer import AbstractCryptographer
from src.shared.models import RealtimeAgentChatData
from utils.transport_secrets import decrypt_transport_secret

from infrastructure.providers.elevenlabs.elevenlabs_agent_provisioner import (
    ElevenLabsAgentProvisioner,
)
from infrastructure.providers.elevenlabs.elevenlabs_realtime_agent_client import (
    ElevenLabsRealtimeAgentClient,
)
from infrastructure.providers.openai.openai_realtime_agent_client import (
    OpenaiRealtimeAgentClient,
    TurnDetectionMode,
)
from infrastructure.transcription.transcription_model import transcription_model_name

_DEFAULT_LLM = "gemini-2.5-flash"


class RealtimeAgentClientFactory:
    """
    The single location where rt_provider → concrete adapter selection lives.
    Adding a new provider means adding one elif here and implementing IRealtimeAgentClient.
    """

    def __init__(
        self,
        elevenlabs_agent_provisioner: ElevenLabsAgentProvisioner,
        transport_cryptographer: AbstractCryptographer,
    ):
        self._el_provisioner = elevenlabs_agent_provisioner
        self._transport_cryptographer = transport_cryptographer

    def create(
        self,
        config: RealtimeAgentChatData,
        rt_tools: list[RealtimeTool],
        instructions: str,
        tool_manager_service: ToolManagerService,
        on_server_event: Callable[[dict], Awaitable[None]],
        is_twilio: bool = False,
        on_usage: Callable[[RealtimeUsage], Awaitable[None]] | None = None,
    ) -> IRealtimeAgentClient:
        """
        Construct and return the correct provider adapter.
        Returns a fully built but NOT yet connected client — caller must await connect().
        `on_usage` receives the usage of every response the provider reports; ElevenLabs
        reports none, so its calls are not metered.

        Raises:
            SecretDecryptionError: `config.rt_api_key` is not a valid transport ciphertext.
        """
        rt_api_key = decrypt_transport_secret(
            self._transport_cryptographer, config.rt_api_key, field_name="rt_api_key"
        )

        if config.rt_provider == "gemini":
            from infrastructure.providers.gemini.gemini_realtime_agent_client import (
                GeminiRealtimeAgentClient,
            )

            client = GeminiRealtimeAgentClient(
                api_key=rt_api_key,
                connection_key=config.connection_key,
                on_server_event=on_server_event,
                tool_manager_service=tool_manager_service,
                rt_tools=rt_tools,
                model=config.rt_model_name,
                voice=config.voice,
                instructions=instructions,
                temperature=config.temperature,
                org_id=config.org_id,
                user_id=config.user_id,
            )
            client.is_twilio = is_twilio
            client.on_usage = on_usage
            return client

        if config.rt_provider == "elevenlabs":
            llm_model = config.llm.config.model if config.llm else _DEFAULT_LLM
            client = ElevenLabsRealtimeAgentClient(
                api_key=rt_api_key,
                connection_key=config.connection_key,
                on_server_event=on_server_event,
                tool_manager_service=tool_manager_service,
                agent_provisioner=self._el_provisioner,
                rt_tools=rt_tools,
                voice=config.voice,
                instructions=instructions,
                temperature=config.temperature,
                llm_model=llm_model,
                tts_model=config.rt_model_name,
                language=config.language,
                org_id=config.org_id,
                user_id=config.user_id,
                rt_agent_definition_id=config.rt_agent_definition_id,
            )
            client.is_twilio = is_twilio
            client.on_usage = on_usage
            return client

        # Default: OpenAI
        client = OpenaiRealtimeAgentClient(
            api_key=rt_api_key,
            connection_key=config.connection_key,
            on_server_event=on_server_event,
            tool_manager_service=tool_manager_service,
            rt_tools=rt_tools,
            model=config.rt_model_name,
            voice=config.voice,
            instructions=instructions,
            input_audio_format="g711_ulaw" if is_twilio else config.input_audio_format,
            output_audio_format="g711_ulaw" if is_twilio else config.output_audio_format,
            turn_detection_mode=TurnDetectionMode.SERVER_VAD,
            org_id=config.org_id,
            user_id=config.user_id,
            base_url=config.rt_base_url,
            transcription_model=transcription_model_name(config),
        )
        client.is_twilio = is_twilio
        client.on_usage = on_usage
        return client
