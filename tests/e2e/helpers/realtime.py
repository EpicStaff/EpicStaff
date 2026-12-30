"""Realtime (voice) helpers: the provider table, agent setup, and a minimal WebSocket client.

The voice page opens `ws(s)://<host>/realtime/?token=<access JWT>&connection_key=<key>`: the key
comes from `POST /api/init-realtime/` and is single-use. The suite has no WebSocket library
(playwright is the only heavy dependency and a browser is more than these checks need), so
`open_voice_socket` speaks just enough RFC 6455 over a plain socket: the upgrade handshake,
reading server frames, and the close code. It sends no audio and never needs a provider.

The token travels in the URL, so nothing here puts the URL or the query in a message.
"""

import base64
import os
import socket
import ssl
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlsplit

from helpers.api import BASE_URL, ApiClient, assert_field_error
from helpers.bootstrap import unique_suffix

VOICE_SOCKET_PATH = "/realtime/"
HANDSHAKE_TIMEOUT_SECONDS = 15
# Close frame opcode and the others a server may send before it; everything else is ignored.
OPCODE_TEXT = 0x1
OPCODE_CLOSE = 0x8
OPCODE_PING = 0x9
MAXIMUM_FRAME_BYTES = 1_000_000


@dataclass(frozen=True)
class RealtimeProvider:
    """One realtime provider's config API and what its serializer validates."""

    name: str
    path: str
    # The field of a realtime agent definition that points at this provider's config.
    agent_config_field: str
    # A field (and two values) a PATCH can change besides the name.
    update_field: str
    first_value: str
    second_value: str
    # A value the serializer refuses, with the field it names and the error code.
    invalid_field: str
    invalid_value: object
    invalid_code: str


OPENAI = RealtimeProvider(
    name="openai",
    path="/api/openai-realtime-configs/",
    agent_config_field="openai_config",
    update_field="voice_recognition_prompt",
    first_value="Expect technical words.",
    second_value="Expect medical words.",
    # `model_name` is a CharField of at most 250 characters. The length is checked before the
    # model catalog, which refuses a shorter unknown name too.
    invalid_field="model_name",
    invalid_value="m" * 251,
    invalid_code="max_length",
)
ELEVENLABS = RealtimeProvider(
    name="elevenlabs",
    path="/api/elevenlabs-realtime-configs/",
    agent_config_field="elevenlabs_config",
    update_field="language",
    first_value="en",
    second_value="de",
    # `language` is a CharField of at most 10 characters.
    invalid_field="language",
    invalid_value="x" * 11,
    invalid_code="max_length",
)
GEMINI = RealtimeProvider(
    name="gemini",
    path="/api/gemini-realtime-configs/",
    agent_config_field="gemini_config",
    update_field="voice_recognition_prompt",
    first_value="Expect technical words.",
    second_value="Expect medical words.",
    # `model_name` is a CharField of at most 250 characters.
    invalid_field="model_name",
    invalid_value="m" * 251,
    invalid_code="max_length",
)
REALTIME_PROVIDERS = [OPENAI, ELEVENLABS, GEMINI]
PROVIDER_IDS = [provider.name for provider in REALTIME_PROVIDERS]


def config_body(**fields: object) -> dict:
    """A realtime config create body: a unique name plus `fields`."""
    return {"custom_name": f"e2e-voice-{unique_suffix()}", **fields}


def create_config(client: ApiClient, provider: RealtimeProvider, **fields: object) -> dict:
    return client.post(provider.path, json=config_body(**fields), expect=201).json()


def assert_field_refused(response, field_name: str, code: str) -> dict:
    """Assert a 400 whose error envelope names `field_name` with `code`; return that error."""
    return assert_field_error(response, 400, field_name, code)


def create_secret(client: ApiClient, value: str) -> int:
    return client.post(
        "/api/secrets/", json={"name": f"e2e-voice-secret-{unique_suffix()}", "value": value}, expect=201
    ).json()["id"]


def create_agent_definition(client: ApiClient) -> dict:
    return client.post(
        "/api/agent-definitions/",
        json={
            "name": f"e2e-voice-agent-{unique_suffix()}",
            "instruction_list": [{"name": "main", "content": "e2e voice agent"}],
        },
        expect=201,
    ).json()


def create_realtime_agent(
    client: ApiClient, provider: RealtimeProvider | None = None, config_id: int | None = None
) -> dict:
    """An agent definition with a realtime definition, pointing at a provider config when given.

    Returns the realtime agent definition; its `agent_definition` is the agent's id.
    """
    agent = create_agent_definition(client)
    body: dict = {"agent_definition": agent["id"]}
    if provider is not None:
        body[provider.agent_config_field] = config_id
    return client.post("/api/realtime-agent-definitions/", json=body, expect=201).json()


def start_voice_session(client: ApiClient, agent_definition_id: int) -> str:
    """`POST /api/init-realtime/`: a single-use connection key for the voice WebSocket."""
    return client.post("/api/init-realtime/", json={"agent_definition_id": agent_definition_id}, expect=201).json()[
        "connection_key"
    ]


@dataclass(frozen=True)
class SocketOutcome:
    """What a WebSocket attempt did.

    `handshake_status` is 101 for an accepted upgrade and the HTTP status of the refusal
    otherwise (a server that closes before accepting answers 403). After an accepted upgrade,
    `ended` says the server closed the connection (a close frame or the connection dropped)
    within the wait, and `close_code` is the code of its close frame when it sent one.
    """

    handshake_status: int
    ended: bool = False
    close_code: int | None = None
    text_messages: list[str] = field(default_factory=list)


class _PeerClosed(Exception):
    """The connection ended before the bytes asked for arrived."""


class _SocketReader:
    def __init__(self, connection: socket.socket, buffered: bytes, deadline: float) -> None:
        self._connection = connection
        self._buffer = buffered
        self._deadline = deadline

    def take(self, count: int) -> bytes:
        while len(self._buffer) < count:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            self._connection.settimeout(remaining)
            chunk = self._connection.recv(65536)
            if not chunk:
                raise _PeerClosed
            self._buffer += chunk
        taken, self._buffer = self._buffer[:count], self._buffer[count:]
        return taken


def _read_frame(reader: _SocketReader) -> tuple[int, bytes]:
    first, second = reader.take(2)
    length = second & 0x7F
    if length == 126:
        length = int.from_bytes(reader.take(2), "big")
    elif length == 127:
        length = int.from_bytes(reader.take(8), "big")
    if length > MAXIMUM_FRAME_BYTES:
        raise ValueError(f"WebSocket frame of {length} bytes is larger than the test client reads")
    mask = reader.take(4) if second & 0x80 else b""
    payload = reader.take(length)
    if mask:
        payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return first & 0x0F, payload


def _masked_close_frame() -> bytes:
    # Client frames must be masked; a close frame with code 1000 and a zero mask.
    return bytes([0x88, 0x82, 0, 0, 0, 0]) + (1000).to_bytes(2, "big")


def _connect(base_url: str) -> tuple[socket.socket, str]:
    parts = urlsplit(base_url)
    secure = parts.scheme == "https"
    port = parts.port or (443 if secure else 80)
    connection = socket.create_connection((parts.hostname, port), timeout=HANDSHAKE_TIMEOUT_SECONDS)
    if secure:
        connection = ssl.create_default_context().wrap_socket(connection, server_hostname=parts.hostname)
    return connection, parts.netloc


def open_voice_socket(query: dict[str, str], *, wait_seconds: float = 20, base_url: str = BASE_URL) -> SocketOutcome:
    """Attempt the voice WebSocket with `query`; wait up to `wait_seconds` for the server to end it.

    A refused upgrade returns at once with its HTTP status. An accepted one is read until the
    server closes the connection or the wait runs out (`ended` is then False), and is closed
    politely.
    """
    connection, host = _connect(base_url)
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET {VOICE_SOCKET_PATH}?{urlencode(query)} HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        connection.sendall(request.encode())
        handshake_deadline = time.monotonic() + HANDSHAKE_TIMEOUT_SECONDS
        raw = b""
        while b"\r\n\r\n" not in raw:
            connection.settimeout(max(handshake_deadline - time.monotonic(), 0.1))
            chunk = connection.recv(65536)
            if not chunk:
                raise AssertionError("the server closed the connection during the WebSocket handshake")
            raw += chunk
        head, _, buffered = raw.partition(b"\r\n\r\n")
        status = int(head.split(b" ", 2)[1])
        if status != 101:
            return SocketOutcome(handshake_status=status)

        reader = _SocketReader(connection, buffered, time.monotonic() + wait_seconds)
        messages: list[str] = []
        try:
            while True:
                opcode, payload = _read_frame(reader)
                if opcode == OPCODE_TEXT:
                    messages.append(payload.decode(errors="replace"))
                elif opcode == OPCODE_CLOSE:
                    code = int.from_bytes(payload[:2], "big") if len(payload) >= 2 else None
                    return SocketOutcome(101, ended=True, close_code=code, text_messages=messages)
                elif opcode == OPCODE_PING:
                    continue
        except (_PeerClosed, ConnectionError):
            return SocketOutcome(101, ended=True, text_messages=messages)
        except TimeoutError:
            try:
                connection.sendall(_masked_close_frame())
            except OSError:
                pass
            return SocketOutcome(101, ended=False, text_messages=messages)
    finally:
        connection.close()
