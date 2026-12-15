from src.shared.models import RealtimeAgentChatData

from domain.services.chat_buffer import split_into_words


def can_transcribe(chat_data: RealtimeAgentChatData) -> bool:
    """Return whether the session can have its own transcription client.

    Only OpenAI has a separate transcription socket, and it needs a transcription key;
    ElevenLabs and Gemini transcribe inside the provider session.
    """
    return chat_data.rt_provider == "openai" and bool(chat_data.transcript_api_key)


def effective_wake_word(chat_data: RealtimeAgentChatData) -> str | None:
    """Return the wake word the session can actually wait for, or None.

    A wake word is heard only through the transcription client, so it counts only when
    one is possible. The session starts in listen mode and offers the stop tool exactly
    when this returns a phrase: without it nothing could wake the agent again.
    """
    wake_word = chat_data.wake_word
    if not wake_word or not split_into_words(wake_word) or not can_transcribe(chat_data):
        return None
    return wake_word.strip()
