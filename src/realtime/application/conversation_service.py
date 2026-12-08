import asyncio
import json
import time
from collections.abc import Callable

from domain.models.chat_mode import ChatMode
from domain.models.realtime_usage import RealtimeUsage
from domain.ports.i_chat_mode_controller import IChatModeController
from domain.ports.i_realtime_agent_client import IRealtimeAgentClient
from domain.ports.i_summarization_client import ISummarizationClient
from domain.ports.i_transcription_client import ITranscriptionClient
from domain.ports.i_transcription_client_factory import ITranscriptionClientFactory
from domain.services.chat_buffer import ChatSummarizedBuffer, split_into_words
from domain.services.summarize_buffer import ChatSummarizedBufferClient
from fastapi import WebSocket, WebSocketDisconnect
from infrastructure.providers.factory import RealtimeAgentClientFactory
from infrastructure.spend.realtime_spend_meter import (
    SPEND_LIMIT_CLOSE_CODE,
    SPEND_LIMIT_CLOSE_REASON,
    RealtimeSpendMeter,
)
from loguru import logger
from src.shared.models import RealtimeAgentChatData
from src.shared.spend import SpendLimitReached
from utils.shorten import shorten_dict
from utils.tokenizer import Tokenizer

from application.agent_chat_end_client import AgentChatEndClient
from application.client_error import ClientErrorCode
from application.tool_manager_service import ToolManagerService


class ConversationService(IChatModeController):
    """
    Use case: manages a browser WebSocket real-time conversation session.
    Implements IChatModeController so StopAgentToolExecutor can switch modes
    without a circular import.
    Zero provider-specific branching in the main message loop.
    """

    def __init__(
        self,
        client_websocket: WebSocket,
        realtime_agent_chat_data: RealtimeAgentChatData,
        instructions: str,
        tool_manager_service: ToolManagerService,
        connections: dict,
        factory: RealtimeAgentClientFactory,
        summ_client: ISummarizationClient,
        transcription_client_factory: ITranscriptionClientFactory,
        chat_end_client: AgentChatEndClient,
        render_client_error: Callable[[ClientErrorCode], dict[str, str]],
        spend_meter: RealtimeSpendMeter | None = None,
    ):
        self.client_websocket = client_websocket
        self.realtime_agent_chat_data = realtime_agent_chat_data
        self.instructions = instructions
        self.tool_manager_service = tool_manager_service
        self.connections = connections
        self.factory = factory
        self.summ_client = summ_client
        self.transcription_client_factory = transcription_client_factory
        self._chat_end_client = chat_end_client
        self._render_client_error = render_client_error
        # None leaves the call unmetered: no limit check and no recorded spend.
        self._spend_meter = spend_meter
        self._spend_limit_reached = False
        self._end_reason = "completed"
        # Each word is a separate trigger: a transcript matches when it contains ANY of
        # them (OR), not the whole wake phrase in order.
        self._wake_words = self._parse_wake_words(realtime_agent_chat_data.wake_word)
        self._buffer, self._summ_buffer_client = self._initialize_buffer(
            max_buffer_tokens=2000, max_chunks_tokens=4000
        )
        self._previous_words: list[str] = []
        self._current_chat_mode = ChatMode.CONVERSATION
        # With a wake word configured the agent must stay silent until it is spoken.
        self.current_chat_mode = ChatMode.LISTEN if self._wake_words else ChatMode.CONVERSATION

        # ElevenLabs handles VAD/transcription internally — StopAgent not supported
        chat_mode_controller = (
            None if realtime_agent_chat_data.rt_provider == "elevenlabs" else self
        )
        self.tool_manager_service.register_tools_from_rt_agent_chat_data(
            realtime_agent_chat_data=realtime_agent_chat_data,
            chat_mode_controller=chat_mode_controller,
        )

    # ------------------------------------------------------------------
    # Chat mode — a property, not a plain field, so entering LISTEN can never
    # skip the buffer flush below no matter where in this class it is assigned.
    # ------------------------------------------------------------------

    @property
    def current_chat_mode(self) -> ChatMode:
        return self._current_chat_mode

    @current_chat_mode.setter
    def current_chat_mode(self, mode: ChatMode) -> None:
        if mode == ChatMode.LISTEN and self._current_chat_mode != ChatMode.LISTEN:
            self._buffer.flush()
            self._previous_words = []
        self._current_chat_mode = mode

    # ------------------------------------------------------------------
    # IChatModeController
    # ------------------------------------------------------------------

    def set_chat_mode(self, mode: ChatMode) -> None:
        self.current_chat_mode = mode

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    async def execute(self):
        start_time = time.monotonic()
        rt_agent_client_task = None
        rt_transcription_client_task = None
        try:
            subprotocols = self.client_websocket.scope.get("subprotocols", [])
            await self.client_websocket.accept(
                subprotocol=subprotocols[0] if subprotocols else None
            )
            # Accepted first, so the browser sees the spend-limit close code rather than
            # a refused handshake.
            if not await self._spend_allowed():
                await self._close_at_spend_limit()
                return

            rt_tools = await self.tool_manager_service.get_realtime_tool_models(
                connection_key=self.realtime_agent_chat_data.connection_key
            )

            rt_agent_client: IRealtimeAgentClient = self.factory.create(
                config=self.realtime_agent_chat_data,
                rt_tools=rt_tools,
                instructions=self.instructions,
                tool_manager_service=self.tool_manager_service,
                on_server_event=self.client_websocket.send_json,
                is_twilio=False,
                on_usage=self._record_usage if self._spend_meter else None,
            )

            rt_transcription_client = self._maybe_create_transcription_client(self._buffer)

            if rt_transcription_client is None and self.current_chat_mode == ChatMode.LISTEN:
                # Without transcription nothing can detect the wake word, so staying in
                # LISTEN would show the user a mode the session can never leave.
                logger.warning(
                    "Wake word configured but provider {} has no transcription client — "
                    "starting in CONVERSATION mode",
                    self.realtime_agent_chat_data.rt_provider,
                )
                self.current_chat_mode = ChatMode.CONVERSATION

            await rt_agent_client.connect()
            if rt_transcription_client is not None:
                await rt_transcription_client.connect()

            self.connections[self.client_websocket] = (
                rt_agent_client,
                rt_transcription_client,
            )
            rt_agent_client_task = asyncio.create_task(rt_agent_client.handle_messages())
            if rt_transcription_client is not None:
                rt_transcription_client_task = asyncio.create_task(
                    rt_transcription_client.handle_messages()
                )

            logger.info("WebSocket connection established")

            while True:
                if (
                    self.current_chat_mode == ChatMode.LISTEN
                    and rt_transcription_client is not None
                ):
                    client = rt_transcription_client
                    last_words: list[str] = self._buffer.get_last_input()

                    if last_words != self._previous_words:
                        self._previous_words = last_words
                        if any(trigger in last_words for trigger in self._wake_words):
                            final_buffer = self._buffer.get_final_buffer()

                            await rt_agent_client.send_conversation_item_to_server(final_buffer)
                            await rt_agent_client.request_response()

                            self._buffer.flush()
                            self.current_chat_mode = ChatMode.CONVERSATION

                    if not self._buffer.check_free_buffer():
                        logger.debug("Starting summarization of the buffer process...")
                        await self._summ_buffer_client.summarize_buffer()

                else:
                    client = rt_agent_client

                if rt_agent_client_task is not None and rt_agent_client_task.done():
                    logger.info(
                        f"RT agent session closed — reconnecting ({self.realtime_agent_chat_data.rt_provider})..."
                    )
                    try:
                        rt_agent_client.server_event_handler.reset()
                        await rt_agent_client.connect()
                        rt_agent_client_task = asyncio.create_task(
                            rt_agent_client.handle_messages()
                        )
                        await rt_agent_client.replay_audio_buffer()
                    except Exception as e:
                        logger.error(f"RT agent reconnect failed: {e}")
                        self._end_reason = "error"
                        break

                try:
                    message: dict = await self.client_websocket.receive_json()
                    if message.get("type") != "input_audio_buffer.append":
                        logger.debug(f"Received message: {shorten_dict(message)}")

                    response = await client.process_message(message)
                    if response:
                        logger.debug(f"Sending response: {response}")
                        await self.client_websocket.send_json(response)

                except json.JSONDecodeError:
                    logger.error("Invalid JSON format")
                    await self.client_websocket.send_json(
                        self._render_client_error(ClientErrorCode.INVALID_JSON)
                    )

                except WebSocketDisconnect:
                    raise

                except Exception as e:
                    logger.exception(
                        "Error processing message connection_key={} org_id={} user_id={}"
                        " rt_agent_definition_id={}: {}",
                        self.realtime_agent_chat_data.connection_key,
                        self.realtime_agent_chat_data.org_id,
                        self.realtime_agent_chat_data.user_id,
                        self.realtime_agent_chat_data.rt_agent_definition_id,
                        e,
                    )
                    await self.client_websocket.send_json(
                        self._render_client_error(ClientErrorCode.MESSAGE_PROCESSING_FAILED)
                    )

        except WebSocketDisconnect:
            logger.info("Client disconnected")
        except Exception:
            logger.exception("Unexpected exception")
            self._end_reason = "error"
        finally:
            try:
                if rt_agent_client_task is not None and not rt_agent_client_task.done():
                    rt_agent_client_task.cancel()

                if (
                    rt_transcription_client_task is not None
                    and not rt_transcription_client_task.done()
                ):
                    rt_transcription_client_task.cancel()

                if self.client_websocket in self.connections:
                    try:
                        await rt_agent_client.close()
                    except Exception:
                        logger.exception("Failed to close the realtime agent client")
                    finally:
                        del self.connections[self.client_websocket]
            finally:
                # The connection_key is single-use (the WebSocket handler deletes it on
                # attach) and the frontend re-runs init-realtime for every reconnect, so
                # the chat's storage account can never be needed again once we get here.
                await self._chat_end_client.end_chat(
                    connection_key=self.realtime_agent_chat_data.connection_key,
                    duration=time.monotonic() - start_time,
                    end_reason=self._end_reason,
                )

    # ------------------------------------------------------------------
    # Spend
    # ------------------------------------------------------------------

    async def _spend_allowed(self) -> bool:
        if self._spend_meter is None:
            return True
        try:
            await self._spend_meter.check(org_id=self.realtime_agent_chat_data.org_id)
        except SpendLimitReached:
            return False
        return True

    async def _record_usage(self, usage: RealtimeUsage) -> None:
        """Record a response's spend; end the call when it reached the limit.

        Closing the browser socket ends the receive loop, whose teardown then closes the
        provider session.
        """
        await self._spend_meter.record(
            org_id=self.realtime_agent_chat_data.org_id,
            provider=self.realtime_agent_chat_data.rt_provider,
            model=self.realtime_agent_chat_data.rt_model_name,
            usage=usage,
        )
        # A response still in flight can report usage after the socket was closed.
        if not self._spend_limit_reached and not await self._spend_allowed():
            await self._close_at_spend_limit()

    async def _close_at_spend_limit(self) -> None:
        self._spend_limit_reached = True
        logger.info(
            "Organisation {} reached its spend limit; closing realtime connection {}",
            self.realtime_agent_chat_data.org_id,
            self.realtime_agent_chat_data.connection_key,
        )
        self._end_reason = "cancelled"
        await self.client_websocket.close(
            code=SPEND_LIMIT_CLOSE_CODE, reason=SPEND_LIMIT_CLOSE_REASON
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_wake_words(wake_word: str | None) -> list[str]:
        if not wake_word:
            return []
        return split_into_words(wake_word)

    def _initialize_buffer(
        self, max_buffer_tokens: int, max_chunks_tokens: int, model: str = "gpt-4o"
    ) -> tuple[ChatSummarizedBuffer, ChatSummarizedBufferClient]:
        tokenizer = Tokenizer(model)
        buffer = ChatSummarizedBuffer(tokenizer, max_buffer_tokens, max_chunks_tokens)
        summ_buffer_client = ChatSummarizedBufferClient(buffer=buffer, summ_client=self.summ_client)
        return buffer, summ_buffer_client

    def _maybe_create_transcription_client(
        self, buffer: ChatSummarizedBuffer
    ) -> ITranscriptionClient | None:
        return self.transcription_client_factory.create(
            config=self.realtime_agent_chat_data,
            on_server_event=self.client_websocket.send_json,
            buffer=buffer,
        )
