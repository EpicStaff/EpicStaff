"""Voice calls spend under the organisation's limits.

Every test enters through `api.main`, the way a browser or Twilio reaches the service, with
the real ConversationService / VoiceCallService and provider adapters. Only the outside
world is replaced: the provider websocket (OpenAI) or Live SDK (Gemini), Django (token
introspection, init-realtime, the chat-end report), the session-item table, and Redis,
which is fakeredis behind realtime's own Redis client.

Usage comes from OpenAI's `response.done` and Gemini's `usageMetadata`, priced with the
per-token prices Django sends in the session data (`rt_model_prices`); the prices below are
litellm's for gpt-realtime and gemini-2.5-flash-native-audio-preview-09-2025.
"""

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis
import httpx
import pytest
from fastapi import WebSocketDisconnect
from google.genai import types

from src.shared.models import RealtimeAgentChatData
from tests.conftest import TOKEN, TRANSPORT_CRYPTOGRAPHER, seal
from tests.infrastructure.providers.gemini_live_fakes import (
    HANG,
    SESSION_RECORD_PATCH,
    patched_gemini_live,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("app_transport_cryptographer")]

ORG_ID = 1
MEMBER = {"active": True, "user_id": 1, "org_ids": [ORG_ID], "is_superadmin": False}
SPEND_LIMIT_CLOSE_CODE = 4429
SPEND_LIMIT_CLOSE_REASON = "spend_limit_reached"
# Long enough for a scripted provider event to be handled; a test waiting this long has failed.
SETTLE_SECONDS = 3.0

# Names no price list knows: a response can only be priced from the prices in the session data.
OPENAI_MODEL = "openai-voice-model"
GEMINI_MODEL = "gemini-voice-model"

# litellm's gpt-realtime entry.
OPENAI_PRICES = {
    "input_cost_per_token": 4e-06,
    "output_cost_per_token": 1.6e-05,
    "input_cost_per_audio_token": 3.2e-05,
    "output_cost_per_audio_token": 6.4e-05,
    "cache_read_input_token_cost": 4e-07,
    "cache_read_input_audio_token_cost": 4e-07,
}
# litellm's gemini-2.5-flash-native-audio-preview-09-2025 entry: no cache-read prices.
GEMINI_PRICES = {
    "input_cost_per_token": 5e-07,
    "output_cost_per_token": 2e-06,
    "input_cost_per_audio_token": 3e-06,
    "output_cost_per_audio_token": 1.2e-05,
}

# A response that read 1200 input tokens (200 of them from the cache) and wrote 300.
OPENAI_RESPONSE_DONE = {
    "type": "response.done",
    "event_id": "event_1",
    "response": {
        "id": "resp_1",
        "object": "realtime.response",
        "status": "completed",
        "output": [],
        "usage": {
            "total_tokens": 1500,
            "input_tokens": 1200,
            "output_tokens": 300,
            "input_token_details": {"cached_tokens": 200, "text_tokens": 1200, "audio_tokens": 0},
            "output_token_details": {"text_tokens": 300, "audio_tokens": 0},
        },
    },
}
# OPENAI_PRICES: input 4e-6, cache read 4e-7, output 1.6e-5 per token.
# 1000 x 4e-6 + 200 x 4e-7 + 300 x 1.6e-5 = 0.004 + 0.00008 + 0.0048
OPENAI_RESPONSE_COST = Decimal("0.00888")

GEMINI_USAGE = types.LiveServerMessage(
    usage_metadata=types.UsageMetadata(
        prompt_token_count=1200, response_token_count=300, total_token_count=1500
    )
)
# GEMINI_PRICES: input 5e-7, output 2e-6 per token.
# 1200 x 5e-7 + 300 x 2e-6 = 0.0006 + 0.0006
GEMINI_USAGE_COST = Decimal("0.0012")

# A spoken exchange: 1000 input tokens (300 text, 700 audio; 250 of them cached: 50 text,
# 200 audio) and 400 output tokens (100 text, 300 audio).
OPENAI_AUDIO_RESPONSE_DONE = {
    "type": "response.done",
    "event_id": "event_2",
    "response": {
        "id": "resp_2",
        "object": "realtime.response",
        "status": "completed",
        "output": [],
        "usage": {
            "total_tokens": 1400,
            "input_tokens": 1000,
            "output_tokens": 400,
            "input_token_details": {
                "text_tokens": 300,
                "audio_tokens": 700,
                "cached_tokens": 250,
                "cached_tokens_details": {"text_tokens": 50, "audio_tokens": 200},
            },
            "output_token_details": {"text_tokens": 100, "audio_tokens": 300},
        },
    },
}
# OPENAI_PRICES: text in 4e-6, cached text 4e-7, audio in 3.2e-5, cached audio 4e-7,
# text out 1.6e-5, audio out 6.4e-5 per token.
#   250 x 4e-6 + 50 x 4e-7 + 500 x 3.2e-5 + 200 x 4e-7 + 100 x 1.6e-5 + 300 x 6.4e-5
# = 0.001 + 0.00002 + 0.016 + 0.00008 + 0.0016 + 0.0192
OPENAI_AUDIO_RESPONSE_COST = Decimal("0.0379")

# A spoken Gemini turn: prompt 200 text + 1000 audio, response 50 text + 250 audio.
GEMINI_AUDIO_USAGE = types.LiveServerMessage(
    usage_metadata=types.UsageMetadata(
        prompt_token_count=1200,
        response_token_count=300,
        total_token_count=1500,
        prompt_tokens_details=[
            types.ModalityTokenCount(modality=types.MediaModality.TEXT, token_count=200),
            types.ModalityTokenCount(modality=types.MediaModality.AUDIO, token_count=1000),
        ],
        response_tokens_details=[
            types.ModalityTokenCount(modality=types.MediaModality.TEXT, token_count=50),
            types.ModalityTokenCount(modality=types.MediaModality.AUDIO, token_count=250),
        ],
    )
)
# GEMINI_PRICES: text in 5e-7, audio in 3e-6,
# text out 2e-6, audio out 1.2e-5 per token.
#   200 x 5e-7 + 1000 x 3e-6 + 50 x 2e-6 + 250 x 1.2e-5 = 0.0001 + 0.003 + 0.0001 + 0.003
GEMINI_AUDIO_USAGE_COST = Decimal("0.0062")


# ---------------------------------------------------------------------------
# The outside world
# ---------------------------------------------------------------------------


class BrowserSocket:
    """The browser's websocket: stays on the line until the server closes it or `hang_up()`."""

    def __init__(self):
        self.url = SimpleNamespace(path="/realtime/")
        self.query_params = {"token": TOKEN}
        self.scope = {"subprotocols": []}
        self.state = SimpleNamespace()
        self.accepted = False
        self.closes: list[dict] = []
        self._gone = asyncio.Event()

    async def accept(self, subprotocol=None, headers=None):
        self.accepted = True

    async def send_json(self, data, mode="text"):
        pass

    async def receive_json(self, mode="text"):
        await self._gone.wait()
        raise WebSocketDisconnect(code=1000)

    async def close(self, code=1000, reason=None):
        # A close before accept never reaches the browser: the handshake is refused instead.
        self.closes.append({"code": code, "reason": reason, "after_accept": self.accepted})
        self._gone.set()

    def hang_up(self):
        self._gone.set()


class TwilioSocket:
    """Twilio's media stream: the `start` frame, then silence until the server closes it."""

    def __init__(self, start_frame: str):
        self._start_frame = start_frame
        self.closes: list[dict] = []
        self._closed = asyncio.Event()

    async def accept(self, subprotocol=None, headers=None):
        pass

    async def receive_text(self):
        return self._start_frame

    async def iter_text(self):
        await self._closed.wait()
        return
        yield  # an async generator

    async def send_json(self, data, mode="text"):
        pass

    async def close(self, code=1000, reason=None):
        self.closes.append({"code": code, "reason": reason})
        self._closed.set()


class OpenAISocket:
    """OpenAI's realtime websocket: plays `events`, then stays open until closed."""

    def __init__(self, events: list[dict]):
        self._events = list(events)
        self.closed = asyncio.Event()

    async def send(self, message):
        pass

    async def close(self, code=1000, reason=""):
        self.closed.set()

    def __aiter__(self):
        return self._messages()

    async def _messages(self):
        for event in self._events:
            yield json.dumps(event)
        await self.closed.wait()


@pytest.fixture
def main_module(monkeypatch):
    """`api.main` with Django, the session-item table and the chat-end report replaced."""
    from api import main as main_module
    from application.agent_chat_end_client import AgentChatEndClient
    from infrastructure.providers.factory import RealtimeAgentClientFactory

    monkeypatch.setattr(
        main_module.django_auth_client, "introspect_token", AsyncMock(return_value=MEMBER)
    )
    # The composition root's factory, opening the keys sealed under the test transport key.
    monkeypatch.setattr(
        main_module,
        "factory",
        RealtimeAgentClientFactory(
            elevenlabs_agent_provisioner=main_module.elevenlabs_agent_provisioner,
            transport_cryptographer=TRANSPORT_CRYPTOGRAPHER,
        ),
    )
    monkeypatch.setattr(AgentChatEndClient, "end_chat", AsyncMock())
    for module in (
        "infrastructure.providers.openai.event_handlers.agent_server_event_handler",
        "infrastructure.providers.openai.event_handlers.agent_client_event_handler",
    ):
        monkeypatch.setattr(f"{module}.save_realtime_session_item_to_db", AsyncMock())
    monkeypatch.setattr(SESSION_RECORD_PATCH, AsyncMock())
    return main_module


@pytest.fixture
def spend_redis(main_module, monkeypatch):
    """Realtime's own Redis client, over a fake server."""
    redis = fakeredis.aioredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
    monkeypatch.setattr(main_module.redis_service, "aioredis_client", redis)
    return redis


@pytest.fixture
def openai_sockets(monkeypatch):
    """Every OpenAI websocket opened, each playing the events queued in `script`."""
    opened: list[OpenAISocket] = []
    script: list[list[dict]] = []

    async def connect(url, **kwargs):
        socket = OpenAISocket(script.pop(0) if script else [])
        opened.append(socket)
        return socket

    monkeypatch.setattr(
        "infrastructure.providers.openai.openai_realtime_agent_client.websockets.connect", connect
    )
    return SimpleNamespace(opened=opened, script=script)


def _chat_data(
    connection_key: str,
    rt_provider: str = "openai",
    model: str = OPENAI_MODEL,
    prices: dict[str, float] = OPENAI_PRICES,
) -> RealtimeAgentChatData:
    return RealtimeAgentChatData.model_construct(
        connection_key=connection_key,
        org_id=ORG_ID,
        user_id=None,
        rt_api_key=seal("sk-provider-key"),
        rt_base_url=None,
        rt_model_name=model,
        rt_model_prices=prices,
        rt_provider=rt_provider,
        rt_agent_definition_id=None,
        wake_word=None,
        voice="alloy",
        temperature=0.7,
        language="en",
        goal="help",
        backstory="assistant",
        role="assistant",
        transcript_api_key=None,
        transcript_model_name=None,
        voice_recognition_prompt=None,
        knowledge_collection_id=None,
        memory=False,
        stop_prompt="stop now",
        tools=[],
        llm=None,
        input_audio_format="pcm16",
        output_audio_format="pcm16",
    )


def _start_browser_call(main_module, chat_data: RealtimeAgentChatData) -> tuple[BrowserSocket, asyncio.Task]:
    main_module.connection_repository.save_connection(connection_key=chat_data.connection_key, data=chat_data)
    browser = BrowserSocket()
    call = asyncio.create_task(
        main_module.root(
            websocket=browser, model=None, connection_key=chat_data.connection_key, db_session=None
        )
    )
    return browser, call


async def _finished(call: asyncio.Task) -> bool:
    """Wait for the call to end on its own; a call still running is cancelled.

    A call that ended by raising re-raises here.
    """
    done, _ = await asyncio.wait({call}, timeout=SETTLE_SECONDS)
    if not done:
        call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        return False
    call.result()
    return True


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


async def _realtime_spend_today(redis) -> Decimal:
    value = await redis.hget(f"org:{ORG_ID}:spend:day:{_today()}:by_source", "realtime")
    return Decimal(value or "0")


async def _when_realtime_spend_appears(redis) -> None:
    deadline = asyncio.get_running_loop().time() + SETTLE_SECONDS
    while await _realtime_spend_today(redis) == 0 and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)


async def _set_yearly_limit(redis, limit: str, spent: str) -> None:
    await redis.hset(f"org:{ORG_ID}:spend:limits", mapping={"year": limit})
    await redis.set(f"org:{ORG_ID}:spend:year:{datetime.now(UTC).year}", spent)


# ---------------------------------------------------------------------------
# Usage is recorded as realtime spend
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("response_done", "expected_cost"),
    [
        pytest.param(OPENAI_RESPONSE_DONE, OPENAI_RESPONSE_COST, id="text-with-cache"),
        pytest.param(OPENAI_AUDIO_RESPONSE_DONE, OPENAI_AUDIO_RESPONSE_COST, id="audio-priced-apart"),
    ],
)
async def test_an_openai_response_adds_its_priced_usage_to_realtime_spend(
    main_module, spend_redis, openai_sockets, response_done, expected_cost
):
    openai_sockets.script.append([response_done])
    browser, call = _start_browser_call(main_module, _chat_data("k-openai-usage"))

    await _when_realtime_spend_appears(spend_redis)
    browser.hang_up()
    await _finished(call)

    assert await _realtime_spend_today(spend_redis) == expected_cost


@pytest.mark.parametrize(
    ("usage", "expected_cost"),
    [
        pytest.param(GEMINI_USAGE, GEMINI_USAGE_COST, id="no-modality-details"),
        pytest.param(GEMINI_AUDIO_USAGE, GEMINI_AUDIO_USAGE_COST, id="audio-priced-apart"),
    ],
)
async def test_a_gemini_turn_adds_its_priced_usage_to_realtime_spend(
    main_module, spend_redis, usage, expected_cost
):
    with patched_gemini_live() as gemini:
        gemini.scripts.append([usage, HANG])
        browser, call = _start_browser_call(
            main_module, _chat_data(
                "k-gemini-usage", rt_provider="gemini", model=GEMINI_MODEL, prices=GEMINI_PRICES
            )
        )

        await _when_realtime_spend_appears(spend_redis)
        browser.hang_up()
        await _finished(call)

    assert await _realtime_spend_today(spend_redis) == expected_cost


# ---------------------------------------------------------------------------
# Calls are refused or closed at the limit
# ---------------------------------------------------------------------------


async def test_a_browser_call_at_the_limit_is_closed_without_opening_a_provider_session(
    main_module, spend_redis, openai_sockets
):
    await _set_yearly_limit(spend_redis, limit="100.00", spent="150")

    browser, call = _start_browser_call(main_module, _chat_data("k-refused"))

    assert await _finished(call), "the call was not ended"
    assert browser.closes == [
        {"code": SPEND_LIMIT_CLOSE_CODE, "reason": SPEND_LIMIT_CLOSE_REASON, "after_accept": True}
    ]
    assert openai_sockets.opened == []


async def test_a_browser_call_is_closed_after_the_response_that_crosses_the_limit(
    main_module, spend_redis, openai_sockets
):
    # Under the limit at connect; the response's $0.00888 takes the year to $0.01388.
    await _set_yearly_limit(spend_redis, limit="0.01", spent="0.005")
    openai_sockets.script.append([OPENAI_RESPONSE_DONE])

    browser, call = _start_browser_call(main_module, _chat_data("k-crosses"))

    assert await _finished(call), "the call was not ended"
    assert await _realtime_spend_today(spend_redis) == OPENAI_RESPONSE_COST
    assert browser.closes == [
        {"code": SPEND_LIMIT_CLOSE_CODE, "reason": SPEND_LIMIT_CLOSE_REASON, "after_accept": True}
    ]
    (provider,) = openai_sockets.opened
    assert provider.closed.is_set()


async def test_a_twilio_call_is_hung_up_after_the_response_that_crosses_the_limit(
    main_module, spend_redis, openai_sockets, monkeypatch
):
    from core import config

    await _set_yearly_limit(spend_redis, limit="0.01", spent="0.005")
    openai_sockets.script.append([OPENAI_RESPONSE_DONE])
    chat_data = _chat_data("k-twilio-crosses")
    main_module.connection_repository.save_connection(connection_key=chat_data.connection_key, data=chat_data)
    stream_token = main_module.stream_token_repository.mint(bound_key="chan-spend")

    # Django's init-realtime hands back the prepared session's connection key.
    real_async_client = httpx.AsyncClient

    def django(request: httpx.Request) -> httpx.Response:
        if str(request.url) == config.INIT_API_URL:
            return httpx.Response(201, json={"connection_key": chat_data.connection_key})
        return httpx.Response(201, json={})

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(transport=httpx.MockTransport(django)),
    )
    twilio = TwilioSocket(
        json.dumps(
            {
                "event": "start",
                "start": {
                    "streamSid": "MZ1",
                    "callSid": "CA1",
                    "customParameters": {"stream_token": stream_token},
                },
                "streamSid": "MZ1",
            }
        )
    )

    call = asyncio.create_task(
        main_module._voice_stream_handler(
            twilio, 42, auth_token=None, stream_bound_key="chan-spend"
        )
    )

    assert await _finished(call), "the call was not ended"
    assert await _realtime_spend_today(spend_redis) == OPENAI_RESPONSE_COST
    assert twilio.closes, "the Twilio media stream was not closed"
    (provider,) = openai_sockets.opened
    assert provider.closed.is_set()
