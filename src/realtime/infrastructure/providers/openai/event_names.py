from typing import Any

# The OpenAI Realtime GA API renamed server events; the browser's realtime client
# (`chats-page/libs/openai`) still handles only the beta names. Every OpenAI session
# that forwards events to the browser — the agent's and the wake-word transcription
# one — must translate them, or the browser drops the event (an `added` item never
# becomes a chat bubble).
_GA_TO_BROWSER_EVENT_TYPE: dict[str, str] = {
    "response.output_audio.delta": "response.audio.delta",
    "response.output_audio.done": "response.audio.done",
    "response.output_audio_transcript.delta": "response.audio_transcript.delta",
    "response.output_audio_transcript.done": "response.audio_transcript.done",
    "response.output_text.delta": "response.text.delta",
    "response.output_text.done": "response.text.done",
    "conversation.item.added": "conversation.item.created",
}


def to_browser_event(data: dict[str, Any]) -> dict[str, Any]:
    """Return the event under the name the browser's realtime client handles.

    A GA event comes back as a renamed copy; any other event is returned as is. The
    caller's dict is never changed, so it can still be persisted under the name
    OpenAI sent.
    """
    event_type = data.get("type", "")
    browser_event_type = _GA_TO_BROWSER_EVENT_TYPE.get(event_type, event_type)
    if browser_event_type == event_type:
        return data
    return {**data, "type": browser_event_type}
