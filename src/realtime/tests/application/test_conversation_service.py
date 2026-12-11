import asyncio
import base64
import json
from typing import NamedTuple

import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from fastapi import WebSocket, WebSocketDisconnect
from src.shared.models import RealtimeAgentChatData
from domain.models.chat_mode import ChatMode
from domain.ports.i_summarization_client import ISummarizationClient
from domain.ports.i_transcription_client_factory import ITranscriptionClientFactory
from application.agent_chat_end_client import AgentChatEndClient
from application.client_error import ClientErrorCode
from application.conversation_service import ConversationService
from application.tool_manager_service import ToolManagerService
from infrastructure.providers.factory import RealtimeAgentClientFactory
from infrastructure.providers.gemini.gemini_realtime_agent_client import GeminiRealtimeAgentClient
from infrastructure.transcription.transcription_client_factory import TranscriptionClientFactory
from tool_executors.stop_agent_tool_executor import STOP_TOOL_NOT_STOPPED_RESULT, STOP_TOOL_STOPPED_RESULT
from tests.conftest import SECRET_SENTINEL, TRANSPORT_CRYPTOGRAPHER, seal
from tests.infrastructure.providers.gemini_live_fakes import (
    SESSION_RECORD_PATCH,
    patch_gemini_clock,
    patched_gemini_live,
    resumption_update,
    server_close,
)


TRANSCRIPTION_KEY = "transcription_key"


def _make_chat_data(
    rt_provider: str = "openai",
    wake_word: str | None = "hey agent",
    transcript_api_key: str | None = None,
) -> RealtimeAgentChatData:
    return RealtimeAgentChatData(
        connection_key="test_key",
        org_id=1,
        rt_api_key="api_key",
        rt_model_name="gpt-4o",
        rt_provider=rt_provider,
        wake_word=wake_word,
        voice="alloy",
        temperature=0.7,
        language="en",
        goal="help",
        backstory="assistant",
        role="assistant",
        knowledge_collection_id=None,
        memory=False,
        stop_prompt="stop now",
        voice_recognition_prompt=None,
        tools=[],
        llm=None,
        transcript_api_key=transcript_api_key,
    )


def _render_error_code(code: ClientErrorCode) -> dict:
    """Stand in for the API renderer: the wording is the API layer's, not the service's."""
    return {"type": "error", "code": code}


@pytest.fixture
def mock_tool_manager():
    tm = MagicMock(spec=ToolManagerService)
    tm.register_tools_from_rt_agent_chat_data = MagicMock()
    return tm


class RecordingChatEndClient(AgentChatEndClient):
    """Records the end report instead of sending it to Django."""

    def __init__(self):
        super().__init__(django_api_base_url="http://django_app:8000/api", django_api_key="test-key")
        self.reports: list[dict] = []

    async def end_chat(self, connection_key: str, duration: float, end_reason: str) -> None:
        self.reports.append(
            {"connection_key": connection_key, "duration": duration, "end_reason": end_reason}
        )


@pytest.fixture
def end_client():
    return RecordingChatEndClient()


@pytest.fixture
def make_service(mock_tool_manager, end_client):
    def _make(
        wake_word: str | None = "hey agent",
        rt_provider: str = "openai",
        transcript_api_key: str | None = None,
    ) -> ConversationService:
        return ConversationService(
            client_websocket=AsyncMock(spec=WebSocket),
            realtime_agent_chat_data=_make_chat_data(
                rt_provider=rt_provider, wake_word=wake_word, transcript_api_key=transcript_api_key
            ),
            instructions="Be helpful.",
            tool_manager_service=mock_tool_manager,
            connections={},
            factory=MagicMock(spec=RealtimeAgentClientFactory),
            summ_client=MagicMock(spec=ISummarizationClient),
            transcription_client_factory=MagicMock(spec=ITranscriptionClientFactory),
            chat_end_client=end_client,
            render_client_error=_render_error_code,
        )

    return _make


@pytest.fixture
def service(make_service):
    return make_service()


# ---------------------------------------------------------------------------
# Wake-word gate — initial chat mode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "wake_word, expected_mode",
    [
        ("hey agent", ChatMode.LISTEN),
        ("Agent!", ChatMode.LISTEN),
        ("", ChatMode.CONVERSATION),
        ("   ", ChatMode.CONVERSATION),
        (None, ChatMode.CONVERSATION),
    ],
)
def test_initial_chat_mode_follows_wake_word(make_service, wake_word, expected_mode):
    service = make_service(wake_word=wake_word, transcript_api_key=TRANSCRIPTION_KEY)

    assert service.current_chat_mode == expected_mode


# ---------------------------------------------------------------------------
# execute — a failing process_message never leaks exception text to the client
# ---------------------------------------------------------------------------


async def _run_until_disconnect(service) -> None:
    """Drive execute() through one client message that the provider fails to process."""

    async def provider_loop():
        await asyncio.Event().wait()

    rt_agent_client = AsyncMock()
    rt_agent_client.handle_messages = provider_loop
    rt_agent_client.process_message = AsyncMock(
        side_effect=RuntimeError(f"upstream rejected api_key={SECRET_SENTINEL}")
    )
    service.factory.create.return_value = rt_agent_client
    service.transcription_client_factory.create.return_value = None
    service.client_websocket.scope = {"subprotocols": []}
    service.client_websocket.receive_json = AsyncMock(
        side_effect=[{"type": "conversation.item.create"}, WebSocketDisconnect()]
    )

    await service.execute()


def _error_payloads(service) -> list[dict]:
    return [
        call.args[0]
        for call in service.client_websocket.send_json.await_args_list
        if call.args[0].get("type") == "error"
    ]


@pytest.mark.asyncio
async def test_process_message_failure_sends_fixed_error_without_exception_text(service):
    await _run_until_disconnect(service)

    error_payloads = _error_payloads(service)
    assert len(error_payloads) == 1
    assert error_payloads[0]["code"] == ClientErrorCode.MESSAGE_PROCESSING_FAILED
    for call in service.client_websocket.send_json.await_args_list:
        assert SECRET_SENTINEL not in str(call.args[0])


@pytest.mark.asyncio
async def test_invalid_json_from_the_client_sends_the_invalid_json_error_and_keeps_the_session(
    make_service,
):
    service = make_service(wake_word=None)
    provider_response = {"type": "response.created"}
    _prepare_session(
        service,
        _provider_client(process_message=AsyncMock(return_value=provider_response)),
        AsyncMock(
            side_effect=[
                json.JSONDecodeError("Expecting value", "not json", 0),
                {"type": "conversation.item.create"},
                WebSocketDisconnect(),
            ]
        ),
    )

    await service.execute()

    sent_payloads = [call.args[0] for call in service.client_websocket.send_json.await_args_list]
    assert sent_payloads == [
        {"type": "chat_mode.updated", "mode": "conversation", "wake_word": None},
        {"type": "error", "code": ClientErrorCode.INVALID_JSON},
        provider_response,
    ]


@pytest.mark.asyncio
async def test_process_message_failure_logs_detail_with_the_connection_key(
    service, captured_log_messages
):
    await _run_until_disconnect(service)

    matching_logs = [log for log in captured_log_messages if SECRET_SENTINEL in log]
    assert len(matching_logs) == 1
    assert "test_key" in matching_logs[0]


# ---------------------------------------------------------------------------
# execute — wake-word gate
# ---------------------------------------------------------------------------


async def _idle_loop():
    await asyncio.Event().wait()


class ExecutedClients(NamedTuple):
    """The two mocked clients execute() can route a client message to."""

    rt_agent_client: AsyncMock
    transcription_client: AsyncMock


async def _run_execute_with_transcription(
    service, transcribed_text: str, before_transcript=None
) -> ExecutedClients:
    """Drive execute() through one audio message whose transcript is `transcribed_text`.

    The transcript lands in the real buffer as the audio message arrives, so the
    wake-word check runs on the loop turn after it. `before_transcript`, if given,
    is awaited with the buffer first — e.g. to simulate an earlier turn and a stop.

    Returns both mocked clients so the caller can assert which one received the
    audio message and whether the handover to the agent happened.
    """
    rt_agent_client = AsyncMock()
    rt_agent_client.handle_messages = _idle_loop
    rt_agent_client.process_message = AsyncMock(return_value=None)
    service.factory.create.return_value = rt_agent_client

    transcription_client = AsyncMock()
    transcription_client.handle_messages = _idle_loop
    transcription_client.process_message = AsyncMock(return_value=None)
    transcription_buffers = []

    def create_transcription_client(config, on_server_event, buffer):
        transcription_buffers.append(buffer)
        return transcription_client

    audio_messages = [{"type": "input_audio_buffer.append"}]

    async def receive_json():
        if not audio_messages:
            raise WebSocketDisconnect()
        [buffer] = transcription_buffers
        if before_transcript is not None:
            await before_transcript(buffer)
        buffer.append(transcribed_text)
        return audio_messages.pop()

    service.transcription_client_factory.create.side_effect = create_transcription_client
    service.client_websocket.scope = {"subprotocols": []}
    service.client_websocket.receive_json = receive_json

    await service.execute()
    return ExecutedClients(
        rt_agent_client=rt_agent_client, transcription_client=transcription_client
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("wake_word", ["hey agent", "Agent!"])
async def test_wake_word_in_transcript_hands_over_to_conversation(make_service, wake_word):
    service = make_service(wake_word=wake_word, transcript_api_key=TRANSCRIPTION_KEY)

    clients = await _run_execute_with_transcription(service, "ok agent, what time is it")

    assert service.current_chat_mode == ChatMode.CONVERSATION
    clients.rt_agent_client.send_conversation_item_to_server.assert_awaited_once()
    clients.rt_agent_client.request_response.assert_awaited_once()
    # The turn that carried the wake word went to transcription, not to the agent.
    clients.transcription_client.process_message.assert_awaited()


@pytest.mark.asyncio
async def test_stop_then_wake_word_does_not_replay_earlier_turn(make_service):
    """Stop-word mid-conversation must flush the buffer: the next wake-word handover
    should send only what was said after the stop, not the whole session history."""
    service = make_service(wake_word="hey agent", transcript_api_key=TRANSCRIPTION_KEY)

    async def earlier_turn_then_stop(buffer):
        # Simulate: the agent is already mid-conversation (a previous wake-word
        # handover already happened), an earlier turn was transcribed, and only
        # then does the user say the stop phrase (StopAgentToolExecutor calls
        # set_chat_mode(LISTEN) mid-session) — a real CONVERSATION->LISTEN transition.
        await service.set_chat_mode(ChatMode.CONVERSATION)
        buffer.append("please remember my address is 42 main street")
        await service.set_chat_mode(ChatMode.LISTEN)

    clients = await _run_execute_with_transcription(
        service, "ok agent, what time is it", before_transcript=earlier_turn_then_stop
    )

    assert service.current_chat_mode == ChatMode.CONVERSATION
    sent_text = clients.rt_agent_client.send_conversation_item_to_server.await_args.args[0]
    assert "42 main street" not in sent_text
    assert "what time is it" in sent_text


@pytest.mark.asyncio
async def test_transcript_without_wake_word_stays_in_listen(make_service):
    service = make_service(wake_word="hey agent", transcript_api_key=TRANSCRIPTION_KEY)

    clients = await _run_execute_with_transcription(service, "what time is it")

    assert service.current_chat_mode == ChatMode.LISTEN
    clients.rt_agent_client.send_conversation_item_to_server.assert_not_awaited()
    clients.rt_agent_client.request_response.assert_not_awaited()
    # The user-visible bug is audio reaching the agent before the wake word:
    # in LISTEN the message must go to transcription only.
    clients.transcription_client.process_message.assert_awaited()
    clients.rt_agent_client.process_message.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "session_ending",
    [server_close(1000, "go away elapsed"), RuntimeError("protocol error")],
    ids=["server-close-reopened-by-the-message-loop", "receive-error-reopened-by-execute"],
)
async def test_a_lost_gemini_session_is_resumed_exactly_once_with_only_the_audio_it_missed(
    make_service, monkeypatch, session_ending
):
    """A server close is reopened inside the Gemini message loop, which keeps running;
    any other end of the loop is reopened by execute(). Never both."""
    service = make_service(wake_word=None, rt_provider="gemini")
    clock = patch_gemini_clock(monkeypatch)
    heard_before_the_handle, said_during_the_outage = b"\x01\x00" * 48, b"\x02\x00" * 48
    with patched_gemini_live() as live, patch(SESSION_RECORD_PATCH, new_callable=AsyncMock):
        live.scripts = [[resumption_update("h1", True), session_ending]]
        service.factory.create.return_value = GeminiRealtimeAgentClient(
            api_key="api_key",
            connection_key="test_key",
            on_server_event=service.client_websocket.send_json,
            tool_manager_service=AsyncMock(),
            instructions="Be helpful.",
        )
        service.transcription_client_factory.create.return_value = None
        service.client_websocket.scope = {"subprotocols": []}

        async def caller_messages():
            yield {"type": "input_audio_buffer.append", "audio": base64.b64encode(heard_before_the_handle).decode()}
            clock.now += 1  # the handle is stored after this audio
            async with asyncio.timeout(2):
                while not live.sessions[0].closed:
                    await asyncio.sleep(0)
            clock.now += 1
            yield {"type": "input_audio_buffer.append", "audio": base64.b64encode(said_during_the_outage).decode()}
            async with asyncio.timeout(2):
                while len(live.sessions) < 2:
                    await asyncio.sleep(0)
            yield {"type": "session.update"}
            raise WebSocketDisconnect()

        messages = caller_messages()

        async def receive_json():
            return await anext(messages)

        service.client_websocket.receive_json = receive_json

        await service.execute()

    _, resumed = live.sessions
    assert resumed.config.session_resumption.handle == "h1"
    assert resumed.config.system_instruction.parts[0].text == "Be helpful."
    assert resumed.turns == []
    # 48 samples at 24 kHz become 32 at 16 kHz. The resumed session gets the outage
    # audio once (replayed, or live when the loop had already reopened it), never
    # the audio Gemini heard before the handle.
    assert [blob.data for blob in resumed.audio] == [b"\x02\x00" * 32]
    assert resumed.closed


# ---------------------------------------------------------------------------
# execute — the chat is reported ended to Django when the session ends
# ---------------------------------------------------------------------------


def _provider_client(**overrides) -> MagicMock:
    client = MagicMock()
    client.connect = AsyncMock()
    client.close = AsyncMock()
    client.process_message = AsyncMock(return_value=None)
    client.handle_messages = _idle_loop
    for name, value in overrides.items():
        setattr(client, name, value)
    return client


def _prepare_session(service, provider_client, receive_json) -> None:
    service.factory.create.return_value = provider_client
    service.transcription_client_factory.create.return_value = None
    service.client_websocket.scope = {"subprotocols": []}
    service.client_websocket.receive_json = receive_json


@pytest.mark.asyncio
async def test_client_disconnect_reports_the_chat_completed(make_service, end_client):
    service = make_service(wake_word=None)
    _prepare_session(
        service,
        _provider_client(),
        AsyncMock(side_effect=[{"type": "input_audio_buffer.append"}, WebSocketDisconnect()]),
    )

    await service.execute()

    (report,) = end_client.reports
    assert report["connection_key"] == "test_key"
    assert report["end_reason"] == "completed"
    assert report["duration"] >= 0


@pytest.mark.asyncio
async def test_unexpected_exception_reports_the_chat_as_error(make_service, end_client):
    service = make_service(wake_word=None)
    _prepare_session(
        service,
        _provider_client(connect=AsyncMock(side_effect=RuntimeError("provider unreachable"))),
        AsyncMock(),
    )

    await service.execute()

    assert [(r["connection_key"], r["end_reason"]) for r in end_client.reports] == [
        ("test_key", "error")
    ]


@pytest.mark.asyncio
async def test_failed_provider_reconnect_reports_the_chat_as_error(make_service, end_client):
    service = make_service(wake_word=None)

    async def provider_loop_that_ends():
        return

    async def client_message():
        # Yield to the event loop so the provider task can finish between messages.
        await asyncio.sleep(0)
        return {"type": "input_audio_buffer.append"}

    _prepare_session(
        service,
        _provider_client(
            connect=AsyncMock(side_effect=[None, RuntimeError("reconnect refused")]),
            handle_messages=provider_loop_that_ends,
        ),
        client_message,
    )

    await service.execute()

    assert [r["end_reason"] for r in end_client.reports] == ["error"]


@pytest.mark.asyncio
async def test_provider_close_failure_still_reports_the_chat_ended(make_service, end_client):
    service = make_service(wake_word=None)
    _prepare_session(
        service,
        _provider_client(close=AsyncMock(side_effect=RuntimeError("close failed"))),
        AsyncMock(side_effect=WebSocketDisconnect()),
    )

    await service.execute()

    assert service.connections == {}
    assert [r["end_reason"] for r in end_client.reports] == ["completed"]


@pytest.mark.asyncio
async def test_failed_accept_still_reports_the_chat_ended(make_service, end_client):
    service = make_service(wake_word=None)
    service.client_websocket.scope = {"subprotocols": []}
    service.client_websocket.accept = AsyncMock(side_effect=RuntimeError("handshake failed"))

    await service.execute()

    assert [(r["connection_key"], r["end_reason"]) for r in end_client.reports] == [
        ("test_key", "error")
    ]


@pytest.mark.asyncio
async def test_a_failing_end_report_does_not_break_the_session_teardown(
    mock_tool_manager, monkeypatch
):
    import httpx

    def django_is_down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("django unreachable")

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(transport=httpx.MockTransport(django_is_down), **kwargs),
    )
    service = ConversationService(
        client_websocket=AsyncMock(spec=WebSocket),
        realtime_agent_chat_data=_make_chat_data(wake_word=None),
        instructions="Be helpful.",
        tool_manager_service=mock_tool_manager,
        connections={},
        factory=MagicMock(spec=RealtimeAgentClientFactory),
        summ_client=MagicMock(spec=ISummarizationClient),
        transcription_client_factory=MagicMock(spec=ITranscriptionClientFactory),
        chat_end_client=AgentChatEndClient("http://django_app:8000/api", "test-key"),
        render_client_error=_render_error_code,
    )
    provider_client = _provider_client()
    _prepare_session(service, provider_client, AsyncMock(side_effect=WebSocketDisconnect()))

    await service.execute()

    provider_client.close.assert_awaited_once()
    assert service.connections == {}


# ---------------------------------------------------------------------------
# Chat mode reported to the browser — `chat_mode.updated`
#
# These sessions run the real tool manager and the real transcription client
# factory; only the provider sockets are replaced.
# ---------------------------------------------------------------------------

CHAT_MODE_EVENT = "chat_mode.updated"
_SESSION_ITEM_WRITES = (
    "infrastructure.transcription.event_handlers.transcription_client_event_handler.save_realtime_session_item_to_db",
    "infrastructure.transcription.event_handlers.transcription_server_event_handler.save_realtime_session_item_to_db",
    "application.conversation_service.save_realtime_session_item_to_db",
)
_TRANSCRIPTION_SERVER_EVENT_WRITE = _SESSION_ITEM_WRITES[1]
_TYPED_TEXT_ECHO_WRITE = _SESSION_ITEM_WRITES[2]


class FakeAgentClient:
    """Stands in for a provider agent client: records what reaches the provider.

    A user text turn reaches the provider either as a forwarded browser
    `conversation.item.create` or as an injected text item; both are recorded
    in `received_texts`. Its message loop emits one provider response event,
    so tests can check what the browser saw before any response. For each text turn
    and each requested response it also records the chat mode the browser had last
    been told, so tests can check the browser hears a mode change before the agent
    answers.
    """

    def __init__(self):
        self.on_server_event = None
        self.received_texts: list[str] = []
        self.processed_messages: list[dict] = []
        self.responses_requested = 0
        self.browser_mode_at_text: list[str | None] = []
        self.browser_mode_at_response_request: list[str | None] = []
        self.server_event_handler = MagicMock()

    def _browser_mode(self) -> str | None:
        # on_server_event is the browser socket's send_json mock.
        modes = [
            call.args[0]["mode"]
            for call in self.on_server_event.await_args_list
            if call.args[0].get("type") == CHAT_MODE_EVENT
        ]
        return modes[-1] if modes else None

    async def connect(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def handle_messages(self) -> None:
        await self.on_server_event({"type": "response.created"})
        await asyncio.Event().wait()

    async def replay_audio_buffer(self) -> None:
        pass

    async def process_message(self, message: dict) -> None:
        self.processed_messages.append(message)
        if message.get("type") == "conversation.item.create":
            for part in message["item"]["content"]:
                if part.get("type") == "input_text":
                    self.received_texts.append(part["text"])
                    self.browser_mode_at_text.append(self._browser_mode())
        if message.get("type") == "response.create":
            self.responses_requested += 1
        return None

    async def send_conversation_item_to_server(self, text: str) -> None:
        self.received_texts.append(text)
        self.browser_mode_at_text.append(self._browser_mode())

    async def request_response(self, data: dict | None = None) -> None:
        self.responses_requested += 1
        self.browser_mode_at_response_request.append(self._browser_mode())


_SOCKET_ENDED = object()


class FakeTranscriptionSocket:
    """Stands in for the OpenAI transcription socket; `say()` delivers a finished transcript.

    `opens` counts the sessions opened to it; `end()` ends the open session, and while
    `refuses_new_sessions` is set any further open fails like an unreachable server.
    """

    def __init__(self):
        self.sent_events: list[dict] = []
        self.opens = 0
        self.refuses_new_sessions = False
        self._incoming: asyncio.Queue = asyncio.Queue()

    async def send(self, message: str) -> None:
        self.sent_events.append(json.loads(message))

    def say(self, transcript: str) -> None:
        self.deliver(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "item_1",
                "content_index": 0,
                "transcript": transcript,
            }
        )

    def deliver(self, event: dict) -> None:
        self._incoming.put_nowait(json.dumps(event))

    def end(self) -> None:
        self._incoming.put_nowait(_SOCKET_ENDED)

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        message = await self._incoming.get()
        if message is _SOCKET_ENDED:
            raise StopAsyncIteration
        return message

    async def close(self) -> None:
        pass


class VoiceSession(NamedTuple):
    service: ConversationService
    agent: FakeAgentClient
    transcription_socket: FakeTranscriptionSocket
    tool_manager: ToolManagerService


async def _let_tasks_run() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


def _typed_message(text: str) -> dict:
    return {
        "type": "conversation.item.create",
        "item": {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": text}],
        },
    }


@pytest.fixture
def make_voice_session(tool_manager, end_client, monkeypatch):
    for target in _SESSION_ITEM_WRITES:
        monkeypatch.setattr(target, AsyncMock())
    transcription_socket = FakeTranscriptionSocket()

    async def open_transcription_socket(url, **kwargs):
        if transcription_socket.refuses_new_sessions:
            raise OSError("transcription server unreachable")
        transcription_socket.opens += 1
        return transcription_socket

    monkeypatch.setattr(
        "infrastructure.transcription.openai_realtime_transcription_client.websockets.connect",
        open_transcription_socket,
    )

    def _make(
        rt_provider: str = "openai",
        wake_word: str | None = "Jarvis",
        has_transcription_key: bool = True,
    ) -> VoiceSession:
        chat_data = _make_chat_data(rt_provider=rt_provider, wake_word=wake_word)
        chat_data.transcript_api_key = seal("sk-transcript") if has_transcription_key else None
        agent = FakeAgentClient()

        def create_agent_client(**kwargs):
            agent.on_server_event = kwargs["on_server_event"]
            return agent

        factory = MagicMock(spec=RealtimeAgentClientFactory)
        factory.create.side_effect = create_agent_client
        websocket = AsyncMock(spec=WebSocket)
        websocket.scope = {"subprotocols": []}
        service = ConversationService(
            client_websocket=websocket,
            realtime_agent_chat_data=chat_data,
            instructions="Be helpful.",
            tool_manager_service=tool_manager,
            connections={},
            factory=factory,
            summ_client=MagicMock(spec=ISummarizationClient),
            transcription_client_factory=TranscriptionClientFactory(TRANSPORT_CRYPTOGRAPHER),
            chat_end_client=end_client,
            render_client_error=_render_error_code,
        )
        return VoiceSession(service, agent, transcription_socket, tool_manager)

    return _make


async def _run(session: VoiceSession, browser) -> None:
    """Run the session with `browser` (an async generator) as the browser socket."""
    messages = browser()

    async def receive_json():
        return await anext(messages)

    session.service.client_websocket.receive_json = receive_json
    await session.service.execute()


def _sent_to_browser(session: VoiceSession) -> list[dict]:
    return [call.args[0] for call in session.service.client_websocket.send_json.await_args_list]


def _chat_mode_events(session: VoiceSession) -> list[dict]:
    return [event for event in _sent_to_browser(session) if event.get("type") == CHAT_MODE_EVENT]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rt_provider", "wake_word", "has_transcription_key", "expected_event", "transcription_opened"),
    [
        ("openai", "Jarvis", True, {"mode": "listen", "wake_word": "Jarvis"}, 1),
        # Transcription only feeds the wake-word check: a key alone opens no socket.
        ("openai", None, True, {"mode": "conversation", "wake_word": None}, 0),
        ("openai", "", True, {"mode": "conversation", "wake_word": None}, 0),
        # The Contract names only the mode here: nothing can hear the wake word.
        ("openai", "Jarvis", False, {"mode": "conversation"}, 0),
        ("elevenlabs", "Jarvis", True, {"mode": "conversation", "wake_word": None}, 0),
        ("gemini", "Jarvis", True, {"mode": "conversation", "wake_word": None}, 0),
    ],
    ids=[
        "openai-wake-word",
        "openai-no-wake-word",
        "openai-blank-wake-word",
        "openai-wake-word-without-transcription-key",
        "elevenlabs-wake-word",
        "gemini-wake-word",
    ],
)
async def test_the_session_start_reports_the_chat_mode_once_before_any_response(
    make_voice_session,
    rt_provider,
    wake_word,
    has_transcription_key,
    expected_event,
    transcription_opened,
):
    session = make_voice_session(
        rt_provider=rt_provider, wake_word=wake_word, has_transcription_key=has_transcription_key
    )

    async def browser():
        await _let_tasks_run()
        raise WebSocketDisconnect()
        yield  # makes this an async generator

    await _run(session, browser)

    [chat_mode_event] = _chat_mode_events(session)
    assert {key: chat_mode_event.get(key) for key in expected_event} == expected_event
    sent_types = [event.get("type") for event in _sent_to_browser(session)]
    assert sent_types.index(CHAT_MODE_EVENT) < sent_types.index("response.created")
    assert session.transcription_socket.opens == transcription_opened


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("wake_word", "mode"), [(None, "conversation"), ("Jarvis", "listen")]
)
async def test_a_session_update_that_keeps_the_mode_sends_no_chat_mode_event(
    make_voice_session, wake_word, mode
):
    session = make_voice_session(wake_word=wake_word)

    async def browser():
        await _let_tasks_run()
        yield {"type": "session.update", "session": {"voice": "verse", "instructions": ""}}
        await _let_tasks_run()
        raise WebSocketDisconnect()

    await _run(session, browser)

    assert [event["mode"] for event in _chat_mode_events(session)] == [mode]


@pytest.mark.asyncio
async def test_the_stop_tool_puts_the_session_back_to_listen_and_tells_the_browser(
    make_voice_session,
):
    session = make_voice_session(wake_word="Jarvis")

    async def browser():
        await _let_tasks_run()
        session.transcription_socket.say("Jarvis, what time is it?")
        await _let_tasks_run()
        # The next loop turn hands the transcript to the agent: the session is in conversation.
        yield {"type": "input_audio_buffer.append", "audio": ""}
        await _let_tasks_run()
        # The model calls the stop tool the way every provider client does.
        stop_results.append(await session.tool_manager.execute("test_key", "stop_agent_tool", {}))
        await _let_tasks_run()
        raise WebSocketDisconnect()

    stop_results: list[str] = []
    await _run(session, browser)

    # The model learns the agent really went back to waiting for the wake word.
    assert stop_results == [STOP_TOOL_STOPPED_RESULT]
    chat_mode_events = _chat_mode_events(session)
    assert [event["mode"] for event in chat_mode_events] == ["listen", "conversation", "listen"]
    # The browser keeps the phrase while it is awake too, to show it after the next stop.
    assert [event["wake_word"] for event in chat_mode_events] == ["Jarvis", "Jarvis", "Jarvis"]
    assert session.service.current_chat_mode == ChatMode.LISTEN
    # The browser hears it is awake before the spoken turn reaches the agent.
    assert session.agent.browser_mode_at_text == ["conversation"]
    assert session.agent.browser_mode_at_response_request == ["conversation"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("wakes_first", "expected_chat_mode_events"),
    [
        (
            False,
            [{"mode": "listen", "wake_word": "Jarvis"}, {"mode": "conversation", "wake_word": None}],
        ),
        (
            True,
            [
                {"mode": "listen", "wake_word": "Jarvis"},
                {"mode": "conversation", "wake_word": "Jarvis"},
                # Already in conversation: no mode change, but the wake word is gone.
                {"mode": "conversation", "wake_word": None},
            ],
        ),
    ],
    ids=["lost_in_listen", "lost_in_conversation"],
)
async def test_a_lost_transcription_session_that_cannot_reopen_leaves_the_chat_in_conversation(
    make_voice_session, wakes_first, expected_chat_mode_events
):
    session = make_voice_session(wake_word="Jarvis")

    async def browser():
        await _let_tasks_run()
        if wakes_first:
            session.transcription_socket.say("Jarvis, what time is it?")
            await _let_tasks_run()
            # The next loop turn hands the transcript to the agent: the session is in conversation.
            yield {"type": "input_audio_buffer.append", "audio": ""}
            await _let_tasks_run()
        session.transcription_socket.refuses_new_sessions = True
        session.transcription_socket.end()
        await _let_tasks_run()
        # The next loop turn finds the transcription session gone and fails to reopen it.
        yield {"type": "input_audio_buffer.append", "audio": ""}
        await _let_tasks_run()
        # Nothing could hear the wake word any more, so stopping must not put the agent to sleep.
        stop_results.append(await session.tool_manager.execute("test_key", "stop_agent_tool", {}))
        await _let_tasks_run()
        raise WebSocketDisconnect()

    stop_results: list[str] = []
    await _run(session, browser)

    # The browser drops the wake word: the session can no longer wait for it, and the
    # refused stop sends no further chat-mode event.
    assert [
        {"mode": event["mode"], "wake_word": event["wake_word"]} for event in _chat_mode_events(session)
    ] == expected_chat_mode_events
    assert session.service.current_chat_mode == ChatMode.CONVERSATION
    # The model is told it did not stop, so it does not claim to the user that it did.
    assert stop_results == [STOP_TOOL_NOT_STOPPED_RESULT]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("wake_word", "heard_before", "typed_text", "expected_texts", "expected_modes"),
    [
        (None, None, "what time is it", ["what time is it"], ["conversation"]),
        (
            "Jarvis",
            None,
            "JARVIS, what time is it?",
            ["JARVIS, what time is it?"],
            ["listen", "conversation"],
        ),
        # What was heard while listening reaches the agent as context before the item.
        (
            "Jarvis",
            "typed",
            "JARVIS, what time is it?",
            ["my name is Bob", "JARVIS, what time is it?"],
            ["listen", "conversation"],
        ),
        (
            "Jarvis",
            "spoken",
            "JARVIS, what time is it?",
            ["my name is Bob", "JARVIS, what time is it?"],
            ["listen", "conversation"],
        ),
        # The wake word was spoken, but typed text arrived before the loop checked the
        # transcript: the spoken wake word still wakes the agent, once, and the typed
        # text joins that single answer instead of falling into the listen buffer.
        (
            "Jarvis",
            "spoken-wake-word",
            "what time is it",
            ["Jarvis, my name is Bob", "what time is it"],
            ["listen", "conversation"],
        ),
    ],
    ids=[
        "conversation",
        "listen-wake-word",
        "listen-wake-word-after-typing",
        "listen-wake-word-after-speech",
        "listen-spoken-wake-word-unchecked-then-typed-without-it",
    ],
)
async def test_typed_text_reaches_the_agent_and_the_server_requests_one_answer(
    make_voice_session,
    monkeypatch,
    wake_word,
    heard_before,
    typed_text,
    expected_texts,
    expected_modes,
):
    """The browser sends only the item; the server asks for the answer. In listen mode
    only a wake word, typed or spoken, wakes the agent."""
    session = make_voice_session(wake_word=wake_word)
    echo_writes = AsyncMock()
    monkeypatch.setattr(_TYPED_TEXT_ECHO_WRITE, echo_writes)

    async def browser():
        await _let_tasks_run()
        if heard_before == "typed":
            yield _typed_message("my name is Bob")
            await _let_tasks_run()
        if heard_before == "spoken":
            session.transcription_socket.say("my name is Bob")
            await _let_tasks_run()
        if heard_before == "spoken-wake-word":
            # Transcribed while the loop waits for the browser, so the loop has not
            # checked it when the typed text arrives.
            session.transcription_socket.say("Jarvis, my name is Bob")
            await _let_tasks_run()
        yield _typed_message(typed_text)
        # The loop passes its wake-word check again before it waits for the disconnect.
        await _let_tasks_run()
        raise WebSocketDisconnect()

    await _run(session, browser)

    assert session.agent.received_texts == expected_texts
    # The agent echoes the typed text itself, so the server neither shows nor saves it.
    echoed_texts = [
        part["text"]
        for event in _sent_to_browser(session)
        if event.get("type") == "conversation.item.created"
        for part in event["item"]["content"]
    ]
    saved_texts = [
        part["text"]
        for call in echo_writes.await_args_list
        for part in call.kwargs["data"]["item"]["content"]
    ]
    assert typed_text not in echoed_texts
    assert typed_text not in saved_texts
    # The typed item itself is forwarded to the provider.
    assert session.agent.processed_messages == [_typed_message(typed_text)]
    assert session.agent.responses_requested == 1
    # The browser hears it is awake before anything reaches the agent.
    assert session.agent.browser_mode_at_text == ["conversation"] * len(expected_texts)
    assert session.agent.browser_mode_at_response_request == ["conversation"]
    assert session.service.current_chat_mode == ChatMode.CONVERSATION
    assert [event["mode"] for event in _chat_mode_events(session)] == expected_modes


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content",
    [
        [{"type": "input_text", "text": "what time is it"}],
        # The echo is built by the server: only the text of input_text parts reaches
        # the browser and the session history, whatever else the browser sent.
        [
            {"type": "input_text", "text": "what time is it", "client_note": "<b>x</b>"},
            {"type": "input_audio", "audio": "AAAA", "transcript": "something else"},
        ],
    ],
    ids=["input-text-only", "extra-parts-and-keys"],
)
async def test_typed_text_without_the_wake_word_is_shown_and_saved_but_does_not_wake_the_agent(
    make_voice_session, monkeypatch, content
):
    session = make_voice_session(wake_word="Jarvis")
    echo_writes = AsyncMock()
    monkeypatch.setattr(_TYPED_TEXT_ECHO_WRITE, echo_writes)

    async def browser():
        await _let_tasks_run()
        yield {
            "type": "conversation.item.create",
            "item": {"type": "message", "role": "user", "content": content},
        }
        await _let_tasks_run()
        raise WebSocketDisconnect()

    await _run(session, browser)

    assert session.agent.processed_messages == []
    assert session.agent.received_texts == []
    assert session.agent.responses_requested == 0
    assert session.service.current_chat_mode == ChatMode.LISTEN
    assert [event["mode"] for event in _chat_mode_events(session)] == ["listen"]
    # No provider echoes the text, so the server shows it to the browser as the user's item.
    [echo] = [
        event for event in _sent_to_browser(session) if event.get("type") == "conversation.item.created"
    ]
    assert {key: echo["item"][key] for key in ("type", "role", "status", "content")} == {
        "type": "message",
        "role": "user",
        "status": "completed",
        "content": [{"type": "input_text", "text": "what time is it"}],
    }
    # ...and keeps it in the session history.
    assert [
        (call.kwargs["data"], call.kwargs["connection_key"], call.kwargs["org_id"])
        for call in echo_writes.await_args_list
    ] == [(echo, "test_key", 1)]


@pytest.mark.asyncio
async def test_a_transcription_item_added_reaches_the_browser_as_created_and_is_saved_as_sent(
    make_voice_session, monkeypatch
):
    """The browser's realtime client handles only the beta event name."""
    session = make_voice_session(wake_word="Jarvis")
    transcription_event_writes = AsyncMock()
    monkeypatch.setattr(_TRANSCRIPTION_SERVER_EVENT_WRITE, transcription_event_writes)
    item_added = {
        "type": "conversation.item.added",
        "event_id": "event_1",
        "item": {"id": "item_1", "type": "message", "role": "user", "content": []},
    }

    async def browser():
        await _let_tasks_run()
        session.transcription_socket.deliver(item_added)
        await _let_tasks_run()
        raise WebSocketDisconnect()
        yield  # makes this an async generator

    await _run(session, browser)

    item_events = [
        event for event in _sent_to_browser(session) if event.get("type", "").startswith("conversation.item")
    ]
    assert item_events == [{**item_added, "type": "conversation.item.created"}]
    assert [call.kwargs["data"] for call in transcription_event_writes.await_args_list] == [item_added]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "item",
    [
        {"type": "message", "role": "user", "content": [{"type": "input_audio", "audio": ""}]},
        {"type": "message", "role": "assistant", "content": [{"type": "input_text", "text": "hi"}]},
    ],
    ids=["user-audio-item", "assistant-text-item"],
)
async def test_an_item_that_is_not_typed_user_text_does_not_wake_the_agent(
    make_voice_session, monkeypatch, item
):
    session = make_voice_session(wake_word="Jarvis")
    transcription_item_writes = AsyncMock()
    monkeypatch.setattr(_SESSION_ITEM_WRITES[0], transcription_item_writes)
    message = {"type": "conversation.item.create", "item": item}

    async def browser():
        await _let_tasks_run()
        yield message
        await _let_tasks_run()
        raise WebSocketDisconnect()

    await _run(session, browser)

    assert session.agent.processed_messages == []
    assert session.agent.responses_requested == 0
    assert session.service.current_chat_mode == ChatMode.LISTEN
    assert [event["mode"] for event in _chat_mode_events(session)] == ["listen"]
    # It is handled as a listen-mode turn: the transcription client records it.
    assert [call.kwargs["data"] for call in transcription_item_writes.await_args_list] == [message]
