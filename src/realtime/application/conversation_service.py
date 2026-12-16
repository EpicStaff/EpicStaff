import asyncio
import json
import time
import uuid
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
from domain.services.wake_word import effective_wake_word
from fastapi import WebSocket, WebSocketDisconnect
from infrastructure.persistence.database import save_realtime_session_item_to_db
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

CHAT_MODE_UPDATED_EVENT = "chat_mode.updated"


class ConversationService(IChatModeController):
    """
    Use case: manages a browser WebSocket real-time conversation session.
    Implements IChatModeController so StopAgentToolExecutor can switch modes
    without a circular import.
    Zero provider-specific branching in the main message loop.

    The browser learns the chat mode from `chat_mode.updated` events: one when the
    provider session is established, then one on every actual mode change.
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
        self._wake_word = effective_wake_word(realtime_agent_chat_data)
        # Each word is a separate trigger: a transcript matches when it contains ANY of
        # them (OR), not the whole wake phrase in order.
        self._wake_words = split_into_words(self._wake_word) if self._wake_word else []
        self._buffer, self._summ_buffer_client = self._initialize_buffer(
            max_buffer_tokens=2000, max_chunks_tokens=4000
        )
        self._previous_words: list[str] = []
        # With a wake word the agent must stay silent until it is spoken.
        self._current_chat_mode = ChatMode.LISTEN if self._wake_word else ChatMode.CONVERSATION
        # Listening needs a live transcription client; once it is lost for good the
        # session stays in conversation, or the agent would never hear its wake word.
        self._can_listen = self._wake_word is not None

        # The tool manager offers the stop tool only when the wake word is effective.
        self.tool_manager_service.register_tools_from_rt_agent_chat_data(
            realtime_agent_chat_data=realtime_agent_chat_data,
            chat_mode_controller=self,
        )

    # ------------------------------------------------------------------
    # Chat mode — read-only here; every change goes through set_chat_mode so
    # entering LISTEN never skips the buffer flush and the browser is always told.
    # ------------------------------------------------------------------

    @property
    def current_chat_mode(self) -> ChatMode:
        return self._current_chat_mode

    # ------------------------------------------------------------------
    # IChatModeController
    # ------------------------------------------------------------------

    async def set_chat_mode(self, mode: ChatMode) -> bool:
        if mode == self._current_chat_mode:
            return True
        if mode == ChatMode.LISTEN and not self._can_listen:
            logger.warning("Staying in conversation mode: no transcription client to listen with")
            return False
        if mode == ChatMode.LISTEN:
            self._buffer.flush()
            self._previous_words = []
        self._current_chat_mode = mode
        await self._send_chat_mode()
        return True

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    async def execute(self):
        start_time = time.monotonic()
        rt_agent_client_task = None
        rt_transcription_client_task = None
        rt_transcription_client: ITranscriptionClient | None = None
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

            rt_transcription_client = self._maybe_create_transcription_client()

            await rt_agent_client.connect()
            if rt_transcription_client is not None:
                await rt_transcription_client.connect()

            # Before the message loops start, so the browser knows the mode before
            # any provider response reaches it.
            await self._send_chat_mode()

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
                # A LISTEN session always has a transcription client: the wake word is
                # effective only when one can be created, and losing it ends listening.
                if self.current_chat_mode == ChatMode.LISTEN:
                    if await self._wake_on_heard_wake_word(rt_agent_client):
                        await rt_agent_client.request_response()

                    if not self._buffer.check_free_buffer():
                        logger.debug("Starting summarization of the buffer process...")
                        await self._summ_buffer_client.summarize_buffer()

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

                if rt_transcription_client_task is not None and rt_transcription_client_task.done():
                    rt_transcription_client_task = await self._reconnect_transcription_client(
                        rt_transcription_client
                    )

                try:
                    message: dict = await self.client_websocket.receive_json()
                    if message.get("type") != "input_audio_buffer.append":
                        logger.debug(f"Received message: {shorten_dict(message)}")

                    # The mode is read after the wait: the stop tool may have changed it.
                    if _is_typed_user_text(message):
                        response = await self._answer_typed_text(rt_agent_client, message)
                    elif self.current_chat_mode == ChatMode.CONVERSATION:
                        response = await rt_agent_client.process_message(message)
                    else:
                        response = await rt_transcription_client.process_message(message)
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

                if rt_transcription_client is not None:
                    try:
                        await rt_transcription_client.close()
                    except Exception:
                        logger.exception("Failed to close the transcription client")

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
            prices=self.realtime_agent_chat_data.rt_model_prices,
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

    async def _send_chat_mode(self) -> None:
        await self.client_websocket.send_json(
            {
                "type": CHAT_MODE_UPDATED_EVENT,
                "mode": self._current_chat_mode.value,
                "wake_word": self._wake_word,
            }
        )

    async def _answer_typed_text(
        self, rt_agent_client: IRealtimeAgentClient, message: dict
    ) -> dict | None:
        """Hand typed user text to the agent and request its answer, under the wake-word rule.

        The wake word applies to typed text as it does to speech. In conversation mode
        the item goes to the agent and the server requests the answer. In listen mode
        typed text without the wake word goes into the listen buffer like transcribed
        speech: the agent does not see it and does not answer, so no provider echoes it
        and the browser gets the user item from here instead. Typed text with the wake
        word switches to conversation (the browser hears the mode change first), sends
        the listen buffer as context, then forwards the item and requests the answer.

        A spoken wake word the main loop has not checked yet (transcribed while the loop
        waited for this message) is checked before the typed text enters the buffer,
        which would otherwise replace it as the buffer's last input. It wakes the agent
        the same way, and the typed item then joins that single answer.

        The server owns the response to typed text: the browser sends only the
        `conversation.item.create`. Gemini and ElevenLabs answer the item on their own
        and treat `request_response` as a no-op, so no provider answers twice.
        """
        if self.current_chat_mode == ChatMode.LISTEN and not await self._wake_on_heard_wake_word(
            rt_agent_client
        ):
            typed_text = _typed_text(message)
            if not any(trigger in split_into_words(typed_text) for trigger in self._wake_words):
                self._buffer.append(typed_text)
                echo = _typed_text_echo(message)
                await self.client_websocket.send_json(echo)
                # No provider sees this text, so the session history gets it from here.
                await save_realtime_session_item_to_db(
                    data=echo,
                    connection_key=self.realtime_agent_chat_data.connection_key,
                    org_id=self.realtime_agent_chat_data.org_id,
                    user_id=self.realtime_agent_chat_data.user_id,
                )
                return None

            await self._wake(rt_agent_client)

        response = await rt_agent_client.process_message(message)
        await rt_agent_client.request_response()
        return response

    async def _wake_on_heard_wake_word(self, rt_agent_client: IRealtimeAgentClient) -> bool:
        """Wake the agent when the buffer's newest transcript carries the wake word.

        Each transcript is checked once: one already seen is skipped. Does not request
        the answer, so the caller can add its own item to it first.

        Returns:
            True when the agent was woken.
        """
        last_words = self._buffer.get_last_input()
        if last_words == self._previous_words:
            return False
        self._previous_words = last_words
        if not any(trigger in last_words for trigger in self._wake_words):
            return False
        await self._wake(rt_agent_client)
        return True

    async def _wake(self, rt_agent_client: IRealtimeAgentClient) -> None:
        """Switch to conversation and give the agent what was heard while listening.

        The browser hears the mode change before the agent can answer. Does not request
        the answer.
        """
        final_buffer = self._buffer.get_final_buffer()
        self._buffer.flush()
        await self.set_chat_mode(ChatMode.CONVERSATION)
        if final_buffer:
            await rt_agent_client.send_conversation_item_to_server(final_buffer)

    async def _reconnect_transcription_client(
        self, rt_transcription_client: ITranscriptionClient
    ) -> asyncio.Task | None:
        """Reconnect a transcription client whose session ended, like the agent's.

        Returns the new message-loop task, or None when the reconnect failed. Then the
        session falls back to conversation for good, so the agent answers instead of
        waiting for a wake word nothing can hear any more.
        """
        logger.info("Transcription session closed — reconnecting...")
        try:
            await rt_transcription_client.connect()
            return asyncio.create_task(rt_transcription_client.handle_messages())
        except Exception as e:
            logger.error(f"Transcription reconnect failed: {e}")
            # The wake word is no longer effective, so the mode event carries null for it.
            self._wake_word = None
            self._wake_words = []
            self._can_listen = False
            if self._current_chat_mode == ChatMode.CONVERSATION:
                # No mode change, but the browser must still learn the wake word is gone.
                await self._send_chat_mode()
            else:
                await self.set_chat_mode(ChatMode.CONVERSATION)
            return None

    def _initialize_buffer(
        self, max_buffer_tokens: int, max_chunks_tokens: int, model: str = "gpt-4o"
    ) -> tuple[ChatSummarizedBuffer, ChatSummarizedBufferClient]:
        tokenizer = Tokenizer(model)
        buffer = ChatSummarizedBuffer(tokenizer, max_buffer_tokens, max_chunks_tokens)
        summ_buffer_client = ChatSummarizedBufferClient(buffer=buffer, summ_client=self.summ_client)
        return buffer, summ_buffer_client

    def _maybe_create_transcription_client(self) -> ITranscriptionClient | None:
        # Transcription only feeds the wake-word check; without an effective wake word
        # the session never listens, so no transcription socket is opened.
        if self._wake_word is None:
            return None
        return self.transcription_client_factory.create(
            config=self.realtime_agent_chat_data,
            on_server_event=self.client_websocket.send_json,
            buffer=self._buffer,
        )


def _is_typed_user_text(message: dict) -> bool:
    if message.get("type") != "conversation.item.create":
        return False
    item = message.get("item") or {}
    return item.get("role") == "user" and any(
        part.get("type") == "input_text" for part in item.get("content") or []
    )


def _typed_text_echo(message: dict) -> dict:
    """Build the `conversation.item.created` that shows typed text as a user message.

    The browser's realtime client renders a completed user item with `input_text`
    content directly; an agent provider would echo typed text in the same shape.
    """
    return {
        "type": "conversation.item.created",
        "event_id": f"event_{uuid.uuid4().hex}",
        "previous_item_id": None,
        "item": {
            "id": f"item_{uuid.uuid4().hex}",
            "object": "realtime.item",
            "type": "message",
            "status": "completed",
            "role": "user",
            "content": [
                {"type": "input_text", "text": part.get("text") or ""}
                for part in message["item"]["content"]
                if part.get("type") == "input_text"
            ],
        },
    }


def _typed_text(message: dict) -> str:
    return " ".join(
        part.get("text") or ""
        for part in message["item"]["content"]
        if part.get("type") == "input_text"
    )
