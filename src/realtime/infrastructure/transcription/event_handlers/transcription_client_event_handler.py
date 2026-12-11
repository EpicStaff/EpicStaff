import json
from collections.abc import Callable, Coroutine
from typing import Any

from loguru import logger

from infrastructure.persistence.database import save_realtime_session_item_to_db


class TranscriptionClientEventHandler:
    """Handles mapping of client websocket events to their corresponding methods."""

    def __init__(self, client):
        """Initialize the event handler with event mappings."""
        from infrastructure.transcription.openai_realtime_transcription_client import (
            OpenaiRealtimeTranscriptionClient,
        )

        self.client: OpenaiRealtimeTranscriptionClient = client
        self.event_map: dict[str, Callable[[Any], Coroutine[Any, Any, None]]] = {
            "input_audio_buffer.append": self.handle_input_audio_buffer_append,
            "session.update": self.handle_session_update,
        }

    async def handle_event(self, data: dict[str, Any]) -> None:
        """Handle incoming event by calling the appropriate method."""
        event_type = data.get("type")

        if event_type != "input_audio_buffer.append":
            logger.debug(f"Processing event type: {event_type}")

        handler = self.event_map.get(event_type, self.unknown_event_handler)
        await handler(data)
        await save_realtime_session_item_to_db(
            data=data,
            connection_key=self.client.connection_key,
            org_id=self.client.org_id,
            user_id=self.client.user_id,
        )

    async def unknown_event_handler(self, data: dict[str, Any]) -> None:
        """Default handler for unknown events."""
        logger.warning(f"Unknown event type received: {json.dumps(data, indent=2)}")

    async def handle_input_audio_buffer_append(self, data: dict[str, Any]) -> None:
        await self.client.send_server(data)

    async def handle_session_update(self, data: dict):
        pass
