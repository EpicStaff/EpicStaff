"""OpenaiRealtimeAgentClient: the events it sends to the OpenAI Realtime API.

`send_server` (the provider websocket) is the external boundary, so it is a recorder.

Tool results on a live voice call used to leave the agent silent until the caller
spoke again: appending a `function_call_output` does not make OpenAI start a new
turn. The Twilio bridge has nobody driving that follow-up, so `call_tool()` requests
it there; the browser's vendored client already does, so it must not be duplicated.
"""

import json

import pytest
from unittest.mock import AsyncMock, patch

from infrastructure.providers.openai.event_handlers.agent_server_event_handler import (
    HIDDEN_ITEM_ID_PREFIX,
)
from infrastructure.providers.openai.openai_realtime_agent_client import OpenaiRealtimeAgentClient
from src.shared.models import PythonCodeData, PythonCodeToolData
from tool_executors.python_code_tool_executor import PythonCodeToolExecutor
from tool_executors.stop_agent_tool_executor import StopAgentToolExecutor
from tests.conftest import INJECTED_TOOL_RESULT, SECRET_SENTINEL, unwrap_tool_result


@pytest.fixture
def client():
    c = OpenaiRealtimeAgentClient(
        api_key="test_key",
        connection_key="conn_1",
        on_server_event=AsyncMock(),
        tool_manager_service=AsyncMock(),
    )
    c.send_server = AsyncMock()
    return c


def _sent(client) -> list[dict]:
    return [call.args[0] for call in client.send_server.await_args_list]


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_fails", [False, True], ids=["tool-ok", "tool-fails"])
@pytest.mark.parametrize(
    ("is_twilio", "expected_types"),
    [(True, ["conversation.item.create", "response.create"]), (False, ["conversation.item.create"])],
    ids=["twilio", "browser"],
)
async def test_tool_output_is_sent_and_twilio_also_requests_the_next_turn(client, is_twilio, expected_types, tool_fails):
    client.is_twilio = is_twilio
    client.tool_manager_service.execute = (
        AsyncMock(side_effect=RuntimeError("tool failed")) if tool_fails else AsyncMock(return_value="ok")
    )

    await client.call_tool("call_1", "search_tool", {"query": "hi"})

    sent = _sent(client)
    # The output is appended before the response is requested.
    assert [event["type"] for event in sent] == expected_types
    assert sent[0]["item"]["call_id"] == "call_1"
    if not tool_fails:
        assert unwrap_tool_result(sent[0]["item"]["output"]) == "ok"


@pytest.mark.asyncio
async def test_tool_result_reaches_openai_inside_the_untrusted_data_envelope(client):
    client.tool_manager_service.execute = AsyncMock(return_value=INJECTED_TOOL_RESULT)

    await client.call_tool("call_1", "search_tool", {"query": "hi"})

    (item_create,) = _sent(client)
    assert item_create["item"]["type"] == "function_call_output"
    assert unwrap_tool_result(item_create["item"]["output"]) == INJECTED_TOOL_RESULT


@pytest.mark.asyncio
async def test_tool_failure_reaches_openai_without_the_exception_text(client, captured_log_messages):
    client.tool_manager_service.execute = AsyncMock(side_effect=RuntimeError(SECRET_SENTINEL))

    await client.call_tool("call_1", "search_tool", {"query": "hi"})

    (item_create,) = _sent(client)
    assert unwrap_tool_result(item_create["item"]["output"]) == "The tool call failed."
    assert SECRET_SENTINEL not in str(item_create)
    # Support finds the detail in the logs by the connection and the tool.
    (log,) = [message for message in captured_log_messages if SECRET_SENTINEL in message]
    assert "conn_1" in log
    assert "search_tool" in log


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("voice", "expected_voice_entry"),
    [
        ("", {}),
        ("marin", {"voice": "marin"}),
        ("Puck", {}),
        ("fable", {}),
    ],
    ids=[
        "blank-means-openai-default",
        "catalog-voice",
        "gemini-voice-gets-openai-default",
        "retired-openai-voice-gets-openai-default",
    ],
)
async def test_connect_sends_the_configured_voice_and_none_when_blank(voice, expected_voice_entry):
    """An empty voice means the provider's default voice: OpenAI picks it when the key is absent.

    A stored voice outside the OpenAI catalog (a definition switched from Gemini, or an
    OpenAI voice since retired) would be refused by OpenAI, so it gets the default too.
    """
    provider_socket = AsyncMock()
    client = OpenaiRealtimeAgentClient(api_key="test_key", connection_key="conn_1", voice=voice)

    with patch(
        "infrastructure.providers.openai.openai_realtime_agent_client.websockets.connect",
        AsyncMock(return_value=provider_socket),
    ):
        await client.connect()

    (frame,) = [call.args[0] for call in provider_socket.send.await_args_list]
    event = json.loads(frame)
    assert event["type"] == "session.update"
    output = event["session"]["audio"]["output"]
    assert {key: output[key] for key in output if key == "voice"} == expected_voice_entry


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("config", "expected"), [({"voice": ""}, "verse"), ({}, "verse"), ({"voice": "coral"}, "coral")],
    ids=["blank-override", "no-override", "explicit-override"],
)
async def test_session_update_voice_falls_back_to_the_clients_voice(client, config, expected):
    client.voice = "verse"

    await client.update_session(config=config)

    (event,) = _sent(client)
    assert event["session"]["audio"]["output"]["voice"] == expected


def _python_tool_executor():
    return PythonCodeToolExecutor(
        python_code_tool_data=PythonCodeToolData(
            id=1,
            name="get weather",
            description="Returns the weather in a city",
            python_code=PythonCodeData(code="def main(): return 1", entrypoint="main"),
        ),
        python_code_executor_service=AsyncMock(),
    )


def _stop_tool_executor():
    return StopAgentToolExecutor(stop_prompt="Say goodbye to stop", chat_mode_controller=AsyncMock())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("make_executor", "name", "description"),
    [
        (_python_tool_executor, "get_weather", "Returns the weather in a city"),
        (_stop_tool_executor, "stop_agent_tool", "Say goodbye to stop"),
    ],
    ids=["python-tool", "stop-tool"],
)
async def test_tool_description_reaches_openai(make_executor, name, description):
    """Without its description the model has only the tool's name to decide when to call it."""
    tool = await make_executor().get_realtime_tool_model()
    client = OpenaiRealtimeAgentClient(api_key="test_key", connection_key="conn_1", rt_tools=[tool])
    client.send_server = AsyncMock()

    await client.update_session(config={})

    (event,) = _sent(client)
    (sent_tool,) = event["session"]["tools"]
    assert (sent_tool["name"], sent_tool.get("description")) == (name, description)


@pytest.mark.asyncio
async def test_wake_word_handover_text_is_sent_as_a_hidden_user_message_with_a_fresh_id(client):
    await client.send_conversation_item_to_server("hello")
    await client.send_conversation_item_to_server("hello")

    first, second = _sent(client)
    assert first["type"] == "conversation.item.create"
    assert {key: first["item"][key] for key in ("type", "role", "content")} == {
        "type": "message",
        "role": "user",
        "content": [{"type": "input_text", "text": "hello"}],
    }
    # Hidden from the UI by the server handler; OpenAI rejects a reused id in a session,
    # and caps item ids at 32 characters.
    ids = [first["item"]["id"], second["item"]["id"]]
    assert all(item_id.startswith(HIDDEN_ITEM_ID_PREFIX) and len(item_id) <= 32 for item_id in ids)
    assert ids[0] != ids[1]
