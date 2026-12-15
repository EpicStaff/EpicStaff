from collections.abc import Awaitable, Callable

from domain.ports.i_transcription_client import ITranscriptionClient
from domain.ports.i_transcription_client_factory import ITranscriptionClientFactory
from domain.services.chat_buffer import ChatSummarizedBuffer
from domain.services.wake_word import can_transcribe
from foundation.cryptographer import AbstractCryptographer
from src.shared.models import RealtimeAgentChatData
from utils.transport_secrets import decrypt_transport_secret

from infrastructure.transcription.openai_realtime_transcription_client import (
    OpenaiRealtimeTranscriptionClient,
)
from infrastructure.transcription.transcription_model import transcription_model_name


class TranscriptionClientFactory(ITranscriptionClientFactory):
    """
    Composition-root factory: the only place that instantiates a transcription
    client. Whether a session can have one at all is `can_transcribe`, which the
    wake-word rule shares, so the two never disagree.
    """

    def __init__(self, transport_cryptographer: AbstractCryptographer):
        self._transport_cryptographer = transport_cryptographer

    def create(
        self,
        config: RealtimeAgentChatData,
        on_server_event: Callable[[dict], Awaitable[None]],
        buffer: ChatSummarizedBuffer,
    ) -> ITranscriptionClient | None:
        if not can_transcribe(config):
            return None
        return OpenaiRealtimeTranscriptionClient(
            api_key=decrypt_transport_secret(
                self._transport_cryptographer,
                config.transcript_api_key,
                field_name="transcript_api_key",
            ),
            connection_key=config.connection_key,
            on_server_event=on_server_event,
            model=transcription_model_name(config),
            language=config.language,
            voice_recognition_prompt=config.voice_recognition_prompt,
            buffer=buffer,
            org_id=config.org_id,
            user_id=config.user_id,
            base_url=config.rt_base_url,
        )
