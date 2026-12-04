"""Ask the Flow Assistant a question and read its streamed reply.

The assistant is a conversation per flow and user: `POST /api/flow-assistants/<graph>/conversations/`
starts one, `POST .../<conversation>/messages/` stores a user message and answers with a
`stream_url` (an SSE ticket in its query), and `GET .../<conversation>/stream/?ticket=...` streams
the reply as `token`, `tool_call`, `tool_result`, `structured` and finally `done` (or `error`)
events, then ends. The reply is stored in the conversation before `done` is sent.
"""

import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import httpx

from helpers.api import ApiClient
from helpers.mock_llm import CHAT_COMPLETIONS_PATH, MockLlmClient
from helpers.redaction import register_secret
from helpers.sse import SSE_CONNECT_TIMEOUT_SECONDS, SseEvent, parse_sse_lines

ASSISTANT_PATH = "/api/flow-assistants/{graph_id}/"
CONVERSATIONS_PATH = "/api/flow-assistants/{graph_id}/conversations/"
# Quiet time allowed between two frames; the mock answers at once, a real model would not.
STREAM_READ_TIMEOUT_SECONDS = 60
STREAM_DEADLINE_SECONDS = 120
LAST_EVENTS = frozenset({"done", "error"})
# The first line of the assistant's instructions, which the mock LLM also recognises it by.
ASSISTANT_PROMPT_MARKER = "Your job is the '"


@dataclass(frozen=True)
class AssistantTurn:
    """One question and the events its reply streamed."""

    graph_id: int
    conversation_id: int
    events: list[SseEvent]

    def of_type(self, event_name: str) -> list[SseEvent]:
        return [event for event in self.events if event.event == event_name]

    @property
    def names_without_tokens(self) -> list[str]:
        return [event.event for event in self.events if event.event != "token"]

    @property
    def token_text(self) -> str:
        return "".join(event.data["content"] for event in self.of_type("token"))

    @property
    def structured(self) -> dict:
        [event] = self.of_type("structured")
        return event.data


def start_conversation(client: ApiClient, graph_id: int) -> int:
    body = client.post(CONVERSATIONS_PATH.format(graph_id=graph_id), json={}, expect=201).json()
    return body["conversation_id"]


def ask_assistant(
    client: ApiClient, graph_id: int, message: str, *, conversation_id: int | None = None
) -> AssistantTurn:
    """Send `message` (in a new conversation unless `conversation_id` is given) and read the reply."""
    if conversation_id is None:
        conversation_id = start_conversation(client, graph_id)
    conversation_path = f"{CONVERSATIONS_PATH.format(graph_id=graph_id)}{conversation_id}/"
    sent = client.post(f"{conversation_path}messages/", json={"message": message}).json()
    ticket = register_secret(parse_qs(urlsplit(sent["stream_url"]).query)["ticket"][0])

    started = time.monotonic()
    events: list[SseEvent] = []
    timeout = httpx.Timeout(SSE_CONNECT_TIMEOUT_SECONDS, read=STREAM_READ_TIMEOUT_SECONDS)
    with client.stream("GET", f"{conversation_path}stream/", params={"ticket": ticket}, timeout=timeout) as response:
        for event in parse_sse_lines(response.iter_lines(), started):
            events.append(event)
            if event.event in LAST_EVENTS or time.monotonic() - started > STREAM_DEADLINE_SECONDS:
                break
    return AssistantTurn(graph_id, conversation_id, events)


def assistant_calls(mock_llm: MockLlmClient, marker: int, flow_name: str) -> list[dict]:
    """Chat completion requests since `marker` that are the assistant's, for the flow named `flow_name`.

    Recognised by the system message: the assistant's instructions, which name the flow.
    """
    calls = []
    for call in mock_llm.calls_since(marker, CHAT_COMPLETIONS_PATH):
        messages = call["body"].get("messages") or []
        system_text = "".join(str(message.get("content")) for message in messages if message.get("role") == "system")
        if ASSISTANT_PROMPT_MARKER in system_text and f"'{flow_name}'" in system_text:
            calls.append(call)
    return calls
