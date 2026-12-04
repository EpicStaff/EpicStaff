"""Chat service helpers: the echo flow, desks (bindings), visitor conversations and the inbox stream.

The operator API (`/chat/operator/v1`) takes the operator's JWT and organization; the public
visitor API (`/chat/public/v1`) takes the desk's public key, then a visitor token, and checks
the request's Origin against the desk's allowed origins.

The operator inbox stream (`GET /chat/operator/v1/inbox/stream?ticket=...`, `InboxStreamController`)
starts from "now": it replays nothing without a `Last-Event-ID`, and sends one `ready` event once
it is subscribed. A test therefore opens the stream, waits for `ready`, and only then causes the
events it expects. `InboxWatcher` reads it on a background thread so the test can act meanwhile.
"""

import threading
import time
import uuid
from dataclasses import dataclass, field

import httpx

from helpers.api import BASE_URL, ApiClient
from helpers.bootstrap import unique_suffix
from helpers.redaction import register_secret
from helpers.sse import SSE_CONNECT_TIMEOUT_SECONDS, SseEvent, parse_sse_lines

OPERATOR_API = "/chat/operator/v1"
PUBLIC_API = "/chat/public/v1"
# The desk accepts visitors from this page origin only.
VISITOR_ORIGIN = "http://localhost"
# A run on the mock-free echo flow takes seconds; the reply comes through a signed callback.
REPLY_TIMEOUT_SECONDS = 120
ECHO_PREFIX = "echo: "
ECHO_CODE = f"def main(user_message):\n    return {ECHO_PREFIX!r} + user_message\n"
NODE_SPACING = 400
READY_EVENT = "ready"
STREAM_READY_TIMEOUT_SECONDS = 30
# The stream pings at each idle interval, so a read this long never fails on a healthy stream.
STREAM_READ_TIMEOUT_SECONDS = 120


@dataclass(frozen=True)
class Desk:
    binding: dict
    public_key: str


def echo_flow_payload(graph_id: int, save_version: int) -> dict:
    """Start (`user_message`, `chat_history`: the chat contract) -> Python (echo) -> End (`reply`)."""
    start_temp_id, python_temp_id, end_temp_id = (str(uuid.uuid4()) for _ in range(3))
    return {
        "save_version": save_version,
        "start_node_list": [
            {
                "temp_id": start_temp_id,
                "graph": graph_id,
                "variables": {"chat_history": [], "user_message": ""},
                "metadata": {"position": {"x": 0, "y": 0}},
            }
        ],
        "python_node_list": [
            {
                "temp_id": python_temp_id,
                "graph": graph_id,
                "node_name": "e2e_echo",
                "input_map": {"user_message": "variables.user_message"},
                "output_variable_path": "variables.reply",
                "python_code": {"code": ECHO_CODE, "entrypoint": "main", "libraries": []},
                "metadata": {"position": {"x": NODE_SPACING, "y": 0}},
            }
        ],
        "end_node_list": [
            {
                "temp_id": end_temp_id,
                "graph": graph_id,
                "output_map": {"reply": "variables.reply"},
                "metadata": {"position": {"x": 2 * NODE_SPACING, "y": 0}},
            }
        ],
        "edge_list": [
            {"graph": graph_id, "start_temp_id": start_temp_id, "end_temp_id": python_temp_id},
            {"graph": graph_id, "start_temp_id": python_temp_id, "end_temp_id": end_temp_id},
        ],
    }


def create_desk(client: ApiClient, graph_id: int, **fields: object) -> Desk:
    """Create a desk on the flow; `fields` override the defaults (name, allowed origins)."""
    body = {
        "name": f"e2e-desk-{unique_suffix()}",
        "graph_id": graph_id,
        "allowed_origins": [VISITOR_ORIGIN],
        **fields,
    }
    binding = client.post(f"{OPERATOR_API}/bindings", json=body, expect=201).json()
    return Desk(binding=binding, public_key=register_secret(binding["public_key"]))


def start_conversation(client: ApiClient, desk: Desk) -> tuple[str, ApiClient]:
    """Open a conversation; return its id and a client carrying its visitor token."""
    body = client.post(f"{PUBLIC_API}/conversations", json={"public_key": desk.public_key}, expect=201).json()
    token = register_secret(body["visitor_token"])
    conversation_client = ApiClient(
        BASE_URL, {"Origin": VISITOR_ORIGIN, "Authorization": f"Bearer {token}"}, "chat-conversation"
    )
    return str(body["conversation_id"]), conversation_client


def send_visitor_message(conversation: ApiClient, conversation_id: str, content: str) -> dict:
    return conversation.post(
        f"{PUBLIC_API}/conversations/{conversation_id}/messages", json={"content": content}, expect=202
    ).json()


def assert_chat_error(response: httpx.Response, status_code: int, code: str) -> dict:
    """The chat service's error body is `{code, message}` (no `status_code`, unlike Django's)."""
    assert response.status_code == status_code, f"Expected {status_code}, got {response.status_code}: {response.text}"
    body = response.json()
    assert body.get("code") == code, f"Expected error code {code!r}, got {body!r}"
    return body


@dataclass
class InboxWatcher:
    """The operator inbox stream, read on a background thread; events are kept in arrival order."""

    client: ApiClient
    events: list[SseEvent] = field(default_factory=list)
    error: BaseException | None = None
    _ready: threading.Event = field(default_factory=threading.Event)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _thread: threading.Thread | None = None

    def start(self, operator_client: ApiClient) -> "InboxWatcher":
        """Open the stream with a ticket minted by `operator_client`; return once it sent `ready`."""
        ticket = register_secret(
            operator_client.post(f"{OPERATOR_API}/inbox/stream-ticket", expect=201).json()["ticket"]
        )
        self._thread = threading.Thread(target=self._read, args=(ticket,), daemon=True)
        self._thread.start()
        if not self._ready.wait(STREAM_READY_TIMEOUT_SECONDS):
            raise AssertionError(
                f"the inbox stream sent no `ready` event within {STREAM_READY_TIMEOUT_SECONDS}s: {self.error!r}"
            )
        return self

    def _read(self, ticket: str) -> None:
        started = time.monotonic()
        timeout = httpx.Timeout(SSE_CONNECT_TIMEOUT_SECONDS, read=STREAM_READ_TIMEOUT_SECONDS)
        try:
            with self.client.stream(
                "GET", f"{OPERATOR_API}/inbox/stream", params={"ticket": ticket}, timeout=timeout
            ) as response:
                for event in parse_sse_lines(response.iter_lines(), started):
                    with self._lock:
                        self.events.append(event)
                    if event.event == READY_EVENT:
                        self._ready.set()
        except Exception as error:  # closing the client from the test ends the read with an error
            self.error = error

    def payloads(self, event_name: str, conversation_id: str) -> list[dict]:
        """Payloads of `event_name` about one conversation (`conversation.updated` names it `id`)."""
        key = "id" if event_name == "conversation.updated" else "conversation_id"
        with self._lock:
            events = list(self.events)
        return [
            event.data
            for event in events
            if event.event == event_name and isinstance(event.data, dict) and event.data.get(key) == conversation_id
        ]

    def close(self) -> None:
        self.client.close()
        if self._thread is not None:
            self._thread.join(timeout=5)
