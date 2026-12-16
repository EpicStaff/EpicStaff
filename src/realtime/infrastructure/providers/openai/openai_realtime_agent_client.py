import json
import uuid
from collections.abc import Awaitable, Callable
from enum import Enum
from typing import Any

import websockets
from application.tool_manager_service import ToolManagerService
from domain.models.realtime_tool import RealtimeTool
from loguru import logger
from src.shared.realtime_voices import voice_ids
from src.shared.untrusted_content import wrap_untrusted_tool_result
from utils.openai_endpoints import derive_realtime_ws_url

from infrastructure.providers.base_realtime_agent_client import (
    TOOL_CALL_FAILED_RESULT,
    BaseRealtimeAgentClient,
)
from infrastructure.providers.openai.event_handlers.agent_client_event_handler import (
    ClientEventHandler,
)
from infrastructure.providers.openai.event_handlers.agent_server_event_handler import (
    HIDDEN_ITEM_ID_PREFIX,
    HIDDEN_ITEM_ID_SUFFIX_LENGTH,
    ServerEventHandler,
)
from infrastructure.transcription.transcription_model import DEFAULT_TRANSCRIPTION_MODEL

# Read at import, so an image missing the catalog fails at start, not on the first call.
_OPENAI_VOICE_IDS = voice_ids("openai")


class TurnDetectionMode(Enum):
    SERVER_VAD = "server_vad"
    MANUAL = "manual"


class OpenaiRealtimeAgentClient(BaseRealtimeAgentClient):
    """
    OpenAI Realtime API adapter.  Implements IRealtimeAgentClient via BaseRealtimeAgentClient.
    """

    def __init__(
        self,
        api_key: str,
        connection_key: str,
        on_server_event: Callable[[dict], Awaitable[None]] | None = None,
        tool_manager_service: ToolManagerService = None,
        rt_tools: list[RealtimeTool] | None = None,
        model: str = "gpt-realtime-1.5",
        voice: str = "",
        instructions: str = "You are a helpful assistant",
        turn_detection_mode: TurnDetectionMode = TurnDetectionMode.SERVER_VAD,
        input_audio_format: str = "pcm16",
        output_audio_format: str = "pcm16",
        org_id: int | None = None,
        user_id: int | None = None,
        base_url: str | None = None,
        transcription_model: str = DEFAULT_TRANSCRIPTION_MODEL,
    ):
        super().__init__(
            api_key=api_key,
            connection_key=connection_key,
            on_server_event=on_server_event,
            org_id=org_id,
            user_id=user_id,
        )

        self.tool_manager_service = tool_manager_service
        self.model = model
        # Empty means OpenAI's default voice: the session config then has no voice.
        # Definitions saved before the voice was checked may hold a voice OpenAI would
        # refuse (a Gemini voice, or one OpenAI retired); those get the default too.
        self.voice = voice if voice in _OPENAI_VOICE_IDS else ""
        if voice and not self.voice:
            logger.warning(
                "OpenAI: voice {!r} is not in the catalog, using the default voice", voice
            )
        self.instructions = instructions
        self.base_url = derive_realtime_ws_url(base_url)
        self.turn_detection_mode = turn_detection_mode
        self.input_audio_format = input_audio_format
        self.output_audio_format = output_audio_format
        self.transcription_model = transcription_model

        self.server_event_handler = ServerEventHandler(self)
        self.client_event_handler = ClientEventHandler(self)
        if rt_tools is None:
            rt_tools = []

        self.tools = []
        for rt_tool in rt_tools:
            if not isinstance(rt_tool, dict):
                rt_tool = rt_tool.model_dump()
            self.tools.append(rt_tool)

        self._current_response_id = None
        self._current_item_id = None
        self._is_responding = False
        self._output_transcript_buffer = ""

    async def connect(self) -> None:
        url = f"{self.base_url}?model={self.model}"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
        }

        self.ws = await websockets.connect(url, extra_headers=headers)

        await self.update_session(
            config={
                "output_modalities": ["audio"],
                "instructions": self.instructions,
                "voice": self.voice,
                "tools": self.tools,
                "tool_choice": "auto",
                "turn_detection": {
                    "type": self.turn_detection_mode.value,
                    "threshold": 0.5,
                    "prefix_padding_ms": 300,
                    "silence_duration_ms": 500,
                },
                "input_audio_format": self.input_audio_format,
                "output_audio_format": self.output_audio_format,
            }
        )

    @staticmethod
    def _ga_audio_format(audio_format: str) -> dict[str, Any]:
        """Translate a legacy beta audio-format string into the GA `audio.*.format` object.

        Beta accepted bare strings ("pcm16", "g711_ulaw", "g711_alaw").
        GA requires `{"type": "audio/pcm"|"audio/pcmu"|"audio/pcma"}`.
        """
        if audio_format == "g711_ulaw":
            return {"type": "audio/pcmu"}
        if audio_format == "g711_alaw":
            return {"type": "audio/pcma"}
        return {"type": "audio/pcm", "rate": 24000}

    async def update_session(self, config: dict[str, Any]) -> None:
        """Update session configuration using the GA `session` object shape.

        The input transcription model is always the configured one: a `config` cannot
        replace it, so a browser `session.update` never overrides the voice configuration.
        """
        voice = config.get("voice") or self.voice
        turn_detection = config.get("turn_detection")
        tool_choice = config.get("tool_choice", "auto")
        raw_modalities = config.get("output_modalities", config.get("modalities", ["audio"]))
        # GA only supports ['text'] or ['audio'], not both combined
        output_modalities = ["audio"] if "audio" in raw_modalities else raw_modalities
        input_audio_format = config.get("input_audio_format", "pcm16")
        output_audio_format = config.get("output_audio_format", "pcm16")

        session: dict[str, Any] = {
            "type": "realtime",
            "model": self.model,
            "output_modalities": output_modalities,
            "instructions": self.instructions,
            "audio": {
                "input": {
                    "format": self._ga_audio_format(input_audio_format),
                    "turn_detection": turn_detection,
                    "transcription": {"model": self.transcription_model},
                    **(
                        {}
                        if input_audio_format in ("g711_ulaw", "g711_alaw")
                        else {"noise_reduction": {"type": "near_field"}}
                    ),
                },
                "output": {
                    "format": self._ga_audio_format(output_audio_format),
                    **({"voice": voice} if voice else {}),
                },
            },
            "include": ["item.input_audio_transcription.logprobs"],
            "tools": self.tools,
            "tool_choice": tool_choice,
        }

        event = {"type": "session.update", "session": session}

        await self.send_server(event)

    async def request_response(self, data: dict | None = None) -> None:
        """
        Request a response from the API. Needed when using manual mode.
        """
        response = {"output_modalities": ["audio"], "tools": self.tools}

        if data is not None:
            client_response: dict = data.get("response")

            if client_response is not None:
                client_response_modalities = client_response.get(
                    "output_modalities",
                    client_response.get("modalities", ["audio"]),
                )
                if client_response_modalities is not None:
                    response["output_modalities"] = client_response_modalities

        event = {
            "type": "response.create",
            "response": response,
        }

        await self.send_server(event)

    async def on_stream_start(self) -> None:
        """Twilio stream started — trigger initial response."""
        await self.send_server(
            {
                "type": "response.create",
                "response": {"output_modalities": ["audio"]},
            }
        )

    async def send_audio(self, ulaw8k_b64: str) -> None:
        """
        Accept base64-encoded µ-law 8kHz audio from Twilio and forward to OpenAI.
        OpenAI is configured with input_audio_format='g711_ulaw' for the Twilio path,
        so no conversion is needed — pass through as-is.
        """
        await self.send_server({"type": "input_audio_buffer.append", "audio": ulaw8k_b64})

    async def send_function_result(self, call_id: str, result: Any) -> None:
        """Send function call result back to the API."""
        event = {
            "type": "conversation.item.create",
            "item": {
                "type": "function_call_output",
                "call_id": call_id,
                "output": result,
            },
        }
        await self.send_server(event)

    async def call_tool(self, call_id: str, tool_name: str, tool_arguments: dict[str, Any]) -> None:
        try:
            tool_result = await self.tool_manager_service.execute(
                connection_key=self.connection_key,
                tool_name=tool_name,
                call_arguments=tool_arguments,
            )
            output = str(tool_result)
        except Exception as e:
            logger.exception(
                "OpenAI: Tool execution failed connection_key={} org_id={} user_id={}"
                " model={} tool={} call_id={}: {}",
                self.connection_key,
                self.org_id,
                self.user_id,
                self.model,
                tool_name,
                call_id,
                e,
            )
            output = TOOL_CALL_FAILED_RESULT

        await self.send_function_result(call_id, wrap_untrusted_tool_result(output))

        if self.is_twilio:
            # Appending a function_call_output item does NOT by itself make the
            # model speak — OpenAI requires an explicit response.create afterward.
            # On the Twilio bridge there is no client driving that follow-up
            # request, so we trigger it here. The browser path already gets one
            # (the vendored realtime client sends response.create itself once it
            # sees the tool-call item complete), so skip it there to avoid firing
            # a redundant response.create while one is already in flight.
            await self.request_response()

    async def process_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process incoming message from the frontend WebSocket."""
        return await self.client_event_handler.handle_event(data=message)

    async def handle_messages(self) -> None:
        """Handle incoming messages from the OpenAI API."""
        logger.info("Starting message handler...")
        try:
            async for message in self.ws:
                try:
                    data = json.loads(message)

                    await self.server_event_handler.handle_event(data)

                except json.JSONDecodeError:
                    logger.exception("Failed to decode API message")
                except Exception as e:
                    logger.exception(f"Error processing API message: {e!s}")

        except websockets.exceptions.ConnectionClosed:
            logger.info("WebSocket connection closed")
        except Exception as e:
            logger.exception(f"Error in message handler: {e!s}")

    async def send_conversation_item_to_server(self, text: str):
        event = {
            "type": "conversation.item.create",
            "item": {
                "id": f"{HIDDEN_ITEM_ID_PREFIX}_{uuid.uuid4().hex[:HIDDEN_ITEM_ID_SUFFIX_LENGTH]}",
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            },
        }
        await self.send_server(event)
