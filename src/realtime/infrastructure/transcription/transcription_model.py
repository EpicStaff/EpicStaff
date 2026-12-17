from src.shared.models import RealtimeAgentChatData

# Used when the voice configuration names no transcription model.
DEFAULT_TRANSCRIPTION_MODEL = "gpt-4o-mini-transcribe"


def transcription_model_name(config: RealtimeAgentChatData) -> str:
    """Return the OpenAI transcription model a session transcribes the user's speech with.

    The same model serves both transcribers of an OpenAI session: the side-channel
    transcription client and the realtime session's own input transcription.
    """
    return config.transcript_model_name or DEFAULT_TRANSCRIPTION_MODEL
