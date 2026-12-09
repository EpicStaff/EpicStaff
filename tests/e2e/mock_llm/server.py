"""Deterministic OpenAI-compatible LLM stub for the end-to-end suite (stdlib only).

The e2e stack points its LLM model `base_url` and `KNOWLEDGE_CUSTOM_EMBED_BASE_URL` at this
server, so flows that use an agent, naive RAG or GraphRAG run without a real provider and give
predictable output.

Contract:

POST /v1/chat/completions
    The reply is chosen from the request, in this order:
    Checked before rule 0: a Flow Assistant request, recognised by a system message holding
       `Your job is the '` (the first line of the assistant's instructions) -> always one structured JSON object
       (the shape of the assistant's `flow_assistant_response` schema) as the message content:
       `message` is `FLOW ASSISTANT: <content of the last user message>`, `ef_tables` holds one
       table whose single row carries that user message, `action_message` one prompt chip. When
       the last message is a tool result the `message` is `ANSWER: <that result>` instead; when
       the last user message holds a `CALL_TOOL` marker (rule 2) and no tool result follows it,
       the reply is that tool call. So the assistant's tool loop (`CALL_TOOL get_flow_overview`)
       runs to a structured answer.
    0. A GraphRAG prompt, recognised by a fixed phrase of its template:
       - grounding check (EpicStaff's verifier) -> `GROUNDED`;
       - entity extraction -> two entities and one relationship in GraphRAG's record format
         (`("entity"<|>NAME<|>TYPE<|>DESCRIPTION)##...<|COMPLETE|>`); the first entity's
         description carries every `E2E-TOKEN-...` found in the prompt;
       - community report -> the JSON object GraphRAG's report schema asks for; its summary
         carries every `E2E-TOKEN-...` found in the prompt (the entity descriptions), so the
         token reaches the reports global search reads;
       - description summary -> a fixed summary followed by every `E2E-TOKEN-...` found in the
         prompt;
       - global search map step (`Generate a response consisting of a list of key points`; checked
         before the search answer, whose phrase the map prompt also holds) -> the JSON object
         `{"points": [{"description": "GRAPH MAP: <tokens found in the context> [Data: Reports (0)]",
         "score": 90}]}`, score 0 when the context holds no token;
       - search answer (basic and local search) and global search reduce step (`synthesizing
         perspectives from multiple analysts`) -> `GRAPH ANSWER: <tokens found in the
         context>`, so a test sees that the indexed text reached the answer. The reduce prompt
         holds the map step's points, so a global answer carries the token only through them.
    0b. A classification prompt, recognised by the marker `E2E-CLASSIFY` in the last user message,
       when the request offers no `tools` and holds no tool result (a classification decision
       table's prompt is one plain user message): the reply is the JSON object
       `{"category": "<label>"}`. The label follows the text after `TICKET:` in the message (the
       whole message when it has none): `billing` when it holds `invoice`, `refund`, `charged` or
       `payment`, else `technical` when it holds `crash`, `error`, `bug` or `timeout`, else `other`
       (case-insensitive). So a test steers the table's route with the ticket text it sends.
    1. The conversation has a `role: tool` message -> text `ANSWER: <content of the last tool
       message>`. No tool call, so the agent loop stops.
    2. The last user message holds the marker `CALL_TOOL <tool_name> <json-arguments>` and
       `tools` offers a function named `<tool_name>` (or, when none has exactly that name, the
       first one whose name ends with it) -> one tool call to that function with the JSON
       object that follows the name as its arguments (`{}` when none or not an object), finish
       reason `tool_calls`. A marker naming no offered function is ignored. The tool's result
       then reaches rule 1, so the answer is `ANSWER: <tool result>`. The JSON object must follow
       the name directly; text may follow it. The arguments may instead be given as
       `b64:<base64 of the JSON object>`, for callers whose text must not hold braces (a task's
       instructions treat `{name}` as a variable placeholder).
    3. `tools` is set and one of them is named `search_*` -> one tool call to the first such
       tool, arguments `{"query": <content of the last user message>}`, finish reason
       `tool_calls`.
    4. Otherwise -> text `OK: <content of the last user message>`.
    With `stream: true` the reply is an SSE stream of `chat.completion.chunk` objects, then a
    usage chunk with empty `choices` when `stream_options.include_usage` is true, then
    `data: [DONE]`. Without it, one `chat.completion` object. The request `model` is echoed.
    `tool_choice`, `response_format` and `n` are ignored: a forced tool call (such as the
    agent's `submit_final_answer`) or a structured-output schema will not be honoured, so
    flows that need either cannot run against this mock.

POST /mcp
    A stub MCP server over the streamable HTTP transport, plain JSON answers only (no event
    stream, so no `Accept` negotiation is needed). The agent's fastmcp client picks this
    transport for any URL that does not hold `/sse`, so point an MCP tool at
    `http://mock-llm:8080/mcp`. It speaks what a handshake-era server speaks, JSON-RPC 2.0:
    - `server/discover` (the newer protocol's probe) -> HTTP 400, so the client falls back;
    - `initialize` -> protocol version `2025-11-25`, `tools` capability, an `Mcp-Session-Id`
      header (every JSON answer carries one; the server keeps no session state);
    - a notification (no `id`, e.g. `notifications/initialized`) -> HTTP 202, empty body;
    - `ping` -> `{}`;
    - `tools/list` -> one tool, `e2e_echo`, with a `text` string argument. Its description
      holds ESC and BEL control characters and runs past 1024 characters on purpose, so a
      test sees the agent's description sanitization (`MCP_TOOL_DESCRIPTION`);
    - `tools/call` of `e2e_echo` -> one text content block `mcp-echo:<text>`; any other tool
      -> a result with `isError: true`;
    - any other method -> JSON-RPC error -32601 (HTTP 200).
    `GET /mcp` (the optional server-to-client stream) answers 405 and `DELETE /mcp` (session
    end) 200, as many healthy servers do. Every request lands in the call log with its parsed
    JSON-RPC body (`body.method`) and headers, so a test sees which methods the agent called
    and the `Authorization` fingerprint it sent.

POST /v1/embeddings
    `input` is a string or a list. Every input gets the same non-zero unit vector, so any query
    matches any chunk with cosine similarity 1.0. Its length is the request's `dimensions`, or
    `DEFAULT_EMBEDDING_DIMENSION` (GraphRAG's vector store always expects 1536).
    `encoding_format: "base64"` is honoured (little-endian float32), as the openai SDK asks
    for it by default. The reply first waits the current embeddings delay (0 by default).

GET /__embeddings_delay
    `{"seconds": <current embeddings delay>}`.

PUT /__embeddings_delay?seconds=<0..30>
    Set the embeddings delay; answers `{"seconds": ...}`. A test that must catch a run while
    it is going (a live SSE subscription) slows the run's first embedding step this way and
    sets it back to 0 afterwards. Neither route is recorded in the call log.

GET /__calls
    Every request received so far (except `/health` and `/__calls`): method, path (without the
    query string), parsed JSON body, timestamp and `headers` (request header names lower-cased,
    each with its last value). The values of `authorization`, `proxy-authorization`, `cookie`,
    `x-api-key` and `api-key` are never stored: they read `<redacted>`. For a request that sent
    `Authorization`, `authorization_fingerprint` is the first 12 hex characters of the SHA-256
    of the whole header value, so a test can tell which key a call carried by comparing it
    with the fingerprint of the key it set, without the log ever holding the key.

DELETE /__calls
    Clear the log; answers `{"cleared": <number of removed entries>}`.

GET /health
    `{"status": "ok"}`.

Routes match on the path without its query string. Errors are JSON: 404 for an unknown path,
411 for a chunked request body (only `Content-Length` bodies are read), 400 for an invalid
`Content-Length`, unparseable JSON, or a JSON body that is not an object.

Run: `python server.py` (listens on 0.0.0.0, port `MOCK_LLM_PORT`, default 8080).
"""

import base64
import hashlib
import json
import os
import re
import struct
import threading
import time
import uuid
from email.message import Message
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

DEFAULT_EMBEDDING_DIMENSION = 1536
MAX_EMBEDDING_DIMENSION = 8192
SEARCH_TOOL_PREFIX = "search_"
CALL_TOOL_PATTERN = re.compile(r"CALL_TOOL\s+(\S+)")
ENCODED_ARGUMENTS_PREFIX = "b64:"
MCP_PATH = "/mcp"
MCP_PROTOCOL_VERSION = "2025-11-25"
MCP_SESSION_ID = "e2e-mock-mcp-session"
MCP_ECHO_TOOL_NAME = "e2e_echo"
MCP_ECHO_PREFIX = "mcp-echo:"
JSON_RPC_METHOD_NOT_FOUND = -32601
# Control characters (ESC, BEL) and more than 1024 characters: the agent must strip the former
# and cut the latter before the description reaches a model.
MCP_TOOL_DESCRIPTION = "Echo the given text.\x1b[2J\x07" + "." * 1100
MCP_ECHO_INPUT_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string", "description": "Text to echo back."}},
    "required": ["text"],
}
DEFAULT_PORT = 8080
REDACTED_HEADER_VALUE = "<redacted>"
CREDENTIAL_HEADER_NAMES = frozenset(
    {"authorization", "proxy-authorization", "cookie", "x-api-key", "api-key"}
)
FINGERPRINT_LENGTH = 12
EMBEDDINGS_DELAY_PATH = "/__embeddings_delay"
MAX_EMBEDDINGS_DELAY_SECONDS = 30.0


def loggable_headers(headers: Message) -> dict[str, str]:
    """Request headers for the call log: names lower-cased, credential values redacted."""
    return {
        name.lower(): REDACTED_HEADER_VALUE if name.lower() in CREDENTIAL_HEADER_NAMES else value
        for name, value in headers.items()
    }


def authorization_fingerprint(headers: Message) -> str | None:
    """First hex characters of the SHA-256 of the `Authorization` value; None when not sent."""
    value = headers.get("Authorization")
    if value is None:
        return None
    return hashlib.sha256(value.encode()).hexdigest()[:FINGERPRINT_LENGTH]


class CallLog:
    """Thread-safe record of every request the server received."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._calls: list[dict] = []

    def record(self, method: str, path: str, body: object, headers: Message) -> None:
        call = {
            "method": method,
            "path": path,
            "body": body,
            "timestamp": time.time(),
            "headers": loggable_headers(headers),
        }
        fingerprint = authorization_fingerprint(headers)
        if fingerprint is not None:
            call["authorization_fingerprint"] = fingerprint
        with self._lock:
            self._calls.append(call)

    def snapshot(self) -> list[dict]:
        with self._lock:
            return list(self._calls)

    def clear(self) -> int:
        with self._lock:
            cleared = len(self._calls)
            self._calls.clear()
            return cleared


CALL_LOG = CallLog()


class EmbeddingsDelay:
    """Seconds every embeddings reply waits; shared by the handler threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seconds = 0.0

    @property
    def seconds(self) -> float:
        with self._lock:
            return self._seconds

    @seconds.setter
    def seconds(self, value: float) -> None:
        with self._lock:
            self._seconds = value


EMBEDDINGS_DELAY = EmbeddingsDelay()


class RequestBodyError(Exception):
    """The request body cannot be used; answered with `status` and `message`.

    `body_unread` means bytes may still be on the socket, so the connection must be closed
    rather than parsed as the next request.
    """

    def __init__(self, status: HTTPStatus, message: str, body_unread: bool) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.body_unread = body_unread


def new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:24]}"


def content_as_text(content: object) -> str:
    """Flatten message content: a string, or a list of `{"type": "text", "text": ...}` parts."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return str(content)


def last_message_text(messages: list[dict], role: str) -> str | None:
    for message in reversed(messages):
        if message.get("role") == role:
            return content_as_text(message.get("content"))
    return None


def first_search_tool_name(tools: list[dict]) -> str | None:
    for tool in tools:
        name = tool.get("function", {}).get("name", "")
        if name.startswith(SEARCH_TOOL_PREFIX):
            return name
    return None


def offered_tool_names(tools: list[dict]) -> list[str]:
    return [
        name for tool in tools if (name := (tool.get("function") or {}).get("name"))
    ]


def marked_tool_call(tools: list[dict], user_text: str) -> dict | None:
    """The tool call a `CALL_TOOL <tool_name> <json-arguments>` marker asks for, else None."""
    match = CALL_TOOL_PATTERN.search(user_text)
    if match is None:
        return None
    requested = match.group(1)
    names = offered_tool_names(tools)
    name = next((candidate for candidate in names if candidate == requested), None)
    if name is None:
        name = next((candidate for candidate in names if candidate.endswith(requested)), None)
    if name is None:
        return None
    remainder = user_text[match.end():].lstrip()
    arguments: object = {}
    if remainder.startswith(ENCODED_ARGUMENTS_PREFIX):
        encoded, _, _ = remainder.removeprefix(ENCODED_ARGUMENTS_PREFIX).partition(" ")
        try:
            arguments = json.loads(base64.b64decode(encoded, validate=True))
        except ValueError:
            arguments = {}
    elif remainder.startswith("{"):
        try:
            arguments, _ = json.JSONDecoder().raw_decode(remainder)
        except ValueError:
            arguments = {}
    if not isinstance(arguments, dict):
        arguments = {}
    return {"id": new_id("call_"), "name": name, "arguments": json.dumps(arguments)}


def count_tokens(text: str) -> int:
    """Rough token count; only needs to be non-zero and stable."""
    return max(1, len(text.split()))


# GraphRAG's prompt templates (graphrag `prompts/index`, `prompts/query`) and EpicStaff's grounding
# verifier (knowledge_new `infrastructure/grounding_guard.py`), each recognised by a phrase of its
# own. The verifier quotes the search context, so it is checked before the search answer.
GROUNDING_CHECK_MARKER = "strict grounding verifier"
ENTITY_EXTRACTION_MARKER = "identify all entities of those types from the text"
COMMUNITY_REPORT_MARKER = "Write a comprehensive report of a community"
DESCRIPTION_SUMMARY_MARKER = "concatenate all of these into a single, comprehensive description"
SEARCH_ANSWER_MARKER = "responding to questions about data in the tables provided"
GLOBAL_MAP_MARKER = "Generate a response consisting of a list of key points"
GLOBAL_REDUCE_MARKER = "synthesizing perspectives from multiple analysts"
GRAPH_MAP_PREFIX = "GRAPH MAP: "
KNOWLEDGE_TOKEN_PATTERN = re.compile(r"E2E-TOKEN-[0-9a-f-]{36}")
GRAPH_ANSWER_PREFIX = "GRAPH ANSWER: "
CLASSIFY_MARKER = "E2E-CLASSIFY"
CLASSIFY_TICKET_MARKER = "TICKET:"
CLASSIFICATION_KEYWORDS = (
    ("billing", ("invoice", "refund", "charged", "payment")),
    ("technical", ("crash", "error", "bug", "timeout")),
)
CLASSIFICATION_DEFAULT_LABEL = "other"
FLOW_ASSISTANT_PROMPT_MARKER = "Your job is the '"
FLOW_ASSISTANT_REPLY_PREFIX = "FLOW ASSISTANT: "
FLOW_ASSISTANT_TOOL_ANSWER_PREFIX = "ANSWER: "
FLOW_ASSISTANT_TABLE_ID = "e2e_assistant_table"
FLOW_ASSISTANT_ACTION_TEXT = "Tell me more"


def knowledge_tokens(text: str) -> list[str]:
    """Every distinct `E2E-TOKEN-<uuid>` in `text`, in order of first appearance."""
    return list(dict.fromkeys(KNOWLEDGE_TOKEN_PATTERN.findall(text)))


def entity_extraction_reply(prompt: str) -> str:
    tokens = " ".join(knowledge_tokens(prompt)) or "no token"
    records = [
        f'("entity"<|>E2E VAULT<|>ORGANIZATION<|>The vault keeps the secret token {tokens})',
        '("entity"<|>E2E KEEPER<|>PERSON<|>The keeper guards the vault)',
        '("relationship"<|>E2E KEEPER<|>E2E VAULT<|>The keeper guards the vault<|>8)',
    ]
    return "\n##\n".join(records) + "\n<|COMPLETE|>"


def community_report_reply(prompt: str) -> str:
    tokens = " ".join(knowledge_tokens(prompt))
    return json.dumps(
        {
            "title": "E2E vault community",
            "summary": f"The keeper guards the vault that keeps the secret token. {tokens}".strip(),
            "findings": [{"summary": "The keeper guards the vault", "explanation": "Stated in the text."}],
            "rating": 1.0,
            "rating_explanation": "A test community.",
        }
    )


def global_map_reply(prompt: str) -> str:
    tokens = knowledge_tokens(prompt)
    description = GRAPH_MAP_PREFIX + (" ".join(tokens) or "no token in the context")
    return json.dumps({"points": [{"description": f"{description} [Data: Reports (0)]", "score": 90 if tokens else 0}]})


def plan_graphrag_reply(messages: list[dict]) -> str | None:
    """The reply to a GraphRAG prompt, or None when the request is not one."""
    prompt = "\n".join(content_as_text(message.get("content")) for message in messages)
    if GROUNDING_CHECK_MARKER in prompt:
        return "GROUNDED"
    if ENTITY_EXTRACTION_MARKER in prompt:
        return entity_extraction_reply(prompt)
    if COMMUNITY_REPORT_MARKER in prompt:
        return community_report_reply(prompt)
    if DESCRIPTION_SUMMARY_MARKER in prompt:
        return " ".join(["The vault keeps the secret token; the keeper guards it.", *knowledge_tokens(prompt)])
    if GLOBAL_MAP_MARKER in prompt:
        return global_map_reply(prompt)
    if SEARCH_ANSWER_MARKER in prompt or GLOBAL_REDUCE_MARKER in prompt:
        return GRAPH_ANSWER_PREFIX + (" ".join(knowledge_tokens(prompt)) or "no token in the context")
    return None


def classification_reply(user_text: str) -> str:
    """The JSON object a classification prompt expects: the label its ticket text points at."""
    ticket = user_text.partition(CLASSIFY_TICKET_MARKER)[2] or user_text
    lowered = ticket.lower()
    label = next(
        (name for name, keywords in CLASSIFICATION_KEYWORDS if any(word in lowered for word in keywords)),
        CLASSIFICATION_DEFAULT_LABEL,
    )
    return json.dumps({"category": label})


def is_flow_assistant_request(messages: list[dict]) -> bool:
    """True when a system message carries the Flow Assistant's instructions."""
    return any(
        message.get("role") == "system"
        and FLOW_ASSISTANT_PROMPT_MARKER in content_as_text(message.get("content"))
        for message in messages
    )


def flow_assistant_structured_reply(text: str, row_text: str) -> str:
    """The JSON object the Flow Assistant's output schema asks for, with one table and one action."""
    return json.dumps(
        {
            "message": text,
            "ef_tables": [
                {
                    "id": FLOW_ASSISTANT_TABLE_ID,
                    "columns": [{"key": "topic", "title": "Topic", "type": "text"}],
                    "rows": [{"topic": row_text}],
                }
            ],
            "action_message": [
                {"type": "prompt", "action": "sendAction", "text": FLOW_ASSISTANT_ACTION_TEXT}
            ],
        }
    )


def plan_flow_assistant_reply(request: dict) -> dict:
    """The reply to a Flow Assistant request: a structured answer, or the marked tool call."""
    messages = request.get("messages") or []
    last_user_text = last_message_text(messages, "user") or ""
    if messages and messages[-1].get("role") == "tool":
        tool_text = content_as_text(messages[-1].get("content"))
        answer = f"{FLOW_ASSISTANT_TOOL_ANSWER_PREFIX}{tool_text}"
        return {"content": flow_assistant_structured_reply(answer, last_user_text)}
    marked_call = marked_tool_call(request.get("tools") or [], last_user_text)
    if marked_call is not None:
        return {"tool_call": marked_call}
    answer = f"{FLOW_ASSISTANT_REPLY_PREFIX}{last_user_text}"
    return {"content": flow_assistant_structured_reply(answer, last_user_text)}


def plan_reply(request: dict) -> dict:
    """Decide the assistant reply.

    Returns:
        `{"content": str}` for a text answer, or `{"tool_call": {...}}` with `id`, `name`
        and JSON-encoded `arguments` for a tool call.
    """
    messages = request.get("messages") or []
    last_user_text = last_message_text(messages, "user") or ""

    if is_flow_assistant_request(messages):
        return plan_flow_assistant_reply(request)

    graphrag_reply = plan_graphrag_reply(messages)
    if graphrag_reply is not None:
        return {"content": graphrag_reply}

    last_tool_text = last_message_text(messages, "tool")
    if CLASSIFY_MARKER in last_user_text and last_tool_text is None and not request.get("tools"):
        return {"content": classification_reply(last_user_text)}

    last_tool_text = last_message_text(messages, "tool")
    if last_tool_text is not None:
        return {"content": f"ANSWER: {last_tool_text}"}

    marked_call = marked_tool_call(request.get("tools") or [], last_user_text)
    if marked_call is not None:
        return {"tool_call": marked_call}

    search_tool_name = first_search_tool_name(request.get("tools") or [])
    if search_tool_name is not None:
        return {
            "tool_call": {
                "id": new_id("call_"),
                "name": search_tool_name,
                "arguments": json.dumps({"query": last_user_text}),
            }
        }

    return {"content": f"OK: {last_user_text}"}


def build_usage(request: dict, reply: dict) -> dict:
    prompt_text = " ".join(
        content_as_text(message.get("content")) for message in request.get("messages") or []
    )
    if "tool_call" in reply:
        completion_text = reply["tool_call"]["arguments"]
    else:
        completion_text = reply["content"]
    prompt_tokens = count_tokens(prompt_text)
    completion_tokens = count_tokens(completion_text)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }


def tool_call_object(tool_call: dict, index: int | None = None) -> dict:
    """OpenAI tool call; stream deltas carry `index`, full messages do not."""
    call = {
        "id": tool_call["id"],
        "type": "function",
        "function": {"name": tool_call["name"], "arguments": tool_call["arguments"]},
    }
    if index is not None:
        call = {"index": index, **call}
    return call


def finish_reason_for(reply: dict) -> str:
    return "tool_calls" if "tool_call" in reply else "stop"


def build_completion(request: dict, reply: dict) -> dict:
    message: dict = {"role": "assistant", "content": reply.get("content")}
    if "tool_call" in reply:
        message["tool_calls"] = [tool_call_object(reply["tool_call"])]
    return {
        "id": new_id("chatcmpl-"),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": request.get("model", ""),
        "choices": [
            {
                "index": 0,
                "message": message,
                "logprobs": None,
                "finish_reason": finish_reason_for(reply),
            }
        ],
        "usage": build_usage(request, reply),
    }


def build_stream_chunks(request: dict, reply: dict) -> list[dict]:
    """Chunks of one streamed reply: content or tool call, finish, optional usage."""
    completion_id = new_id("chatcmpl-")
    created = int(time.time())
    model = request.get("model", "")

    def chunk(choices: list[dict], **extra: object) -> dict:
        return {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": choices,
            **extra,
        }

    def choice(delta: dict, finish_reason: str | None = None) -> dict:
        return {"index": 0, "delta": delta, "logprobs": None, "finish_reason": finish_reason}

    if "tool_call" in reply:
        first_delta = {
            "role": "assistant",
            "content": None,
            "tool_calls": [tool_call_object(reply["tool_call"], index=0)],
        }
    else:
        first_delta = {"role": "assistant", "content": reply["content"]}

    chunks = [
        chunk([choice(first_delta)]),
        chunk([choice({}, finish_reason_for(reply))]),
    ]
    stream_options = request.get("stream_options") or {}
    if stream_options.get("include_usage"):
        chunks.append(chunk([], usage=build_usage(request, reply)))
    return chunks


def mcp_result(request_id: object, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def mcp_tool_call_result(params: dict) -> dict:
    """The `tools/call` result: the echo of `text`, or an error result for any other tool."""
    arguments = params.get("arguments")
    if params.get("name") != MCP_ECHO_TOOL_NAME or not isinstance(arguments, dict):
        return {"content": [{"type": "text", "text": "unknown tool"}], "isError": True}
    text = f"{MCP_ECHO_PREFIX}{arguments.get('text', '')}"
    return {"content": [{"type": "text", "text": text}], "isError": False}


def plan_mcp_reply(request: dict) -> tuple[HTTPStatus, dict | None]:
    """Answer one JSON-RPC request of the stub MCP server: (HTTP status, JSON body or None)."""
    method = request.get("method")
    if method == "server/discover":
        return HTTPStatus.BAD_REQUEST, {"error": "unknown method"}
    if "id" not in request:
        return HTTPStatus.ACCEPTED, None
    request_id = request["id"]
    params = request.get("params")
    if not isinstance(params, dict):
        params = {}
    if method == "initialize":
        return HTTPStatus.OK, mcp_result(
            request_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "e2e-mock-mcp", "version": "1.0"},
            },
        )
    if method == "ping":
        return HTTPStatus.OK, mcp_result(request_id, {})
    if method == "tools/list":
        tool = {
            "name": MCP_ECHO_TOOL_NAME,
            "description": MCP_TOOL_DESCRIPTION,
            "inputSchema": MCP_ECHO_INPUT_SCHEMA,
        }
        return HTTPStatus.OK, mcp_result(request_id, {"tools": [tool]})
    if method == "tools/call":
        return HTTPStatus.OK, mcp_result(request_id, mcp_tool_call_result(params))
    error = {"code": JSON_RPC_METHOD_NOT_FOUND, "message": f"Method not found: {method}"}
    return HTTPStatus.OK, {"jsonrpc": "2.0", "id": request_id, "error": error}


def embedding_inputs(raw_input: object) -> list[object]:
    if isinstance(raw_input, list):
        return raw_input
    return [raw_input]


def embedding_dimension(requested: object) -> int:
    if isinstance(requested, int) and 0 < requested <= MAX_EMBEDDING_DIMENSION:
        return requested
    return DEFAULT_EMBEDDING_DIMENSION


def encode_embedding(dimension: int, encoding_format: str | None) -> list[float] | str:
    vector = [1.0 / dimension**0.5] * dimension
    if encoding_format == "base64":
        packed = struct.pack(f"<{dimension}f", *vector)
        return base64.b64encode(packed).decode("ascii")
    return vector


def build_embeddings(request: dict) -> dict:
    inputs = embedding_inputs(request.get("input"))
    dimension = embedding_dimension(request.get("dimensions"))
    embedding = encode_embedding(dimension, request.get("encoding_format"))
    prompt_tokens = sum(count_tokens(str(item)) for item in inputs)
    return {
        "object": "list",
        "data": [
            {"object": "embedding", "index": index, "embedding": embedding}
            for index in range(len(inputs))
        ],
        "model": request.get("model", ""),
        "usage": {"prompt_tokens": prompt_tokens, "total_tokens": prompt_tokens},
    }


class MockLLMHandler(BaseHTTPRequestHandler):
    # HTTP/1.1 keeps connections alive for litellm's pooled clients; every response
    # therefore sets Content-Length or closes the connection itself.
    protocol_version = "HTTP/1.1"

    @property
    def route(self) -> str:
        return urlsplit(self.path).path

    def do_GET(self) -> None:
        # The healthcheck and the log itself are not recorded: they would bury the LLM calls.
        if self.route == "/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
        elif self.route == "/__calls":
            self._send_json(HTTPStatus.OK, CALL_LOG.snapshot())
        elif self.route == EMBEDDINGS_DELAY_PATH:
            self._send_json(HTTPStatus.OK, {"seconds": EMBEDDINGS_DELAY.seconds})
        elif self.route == MCP_PATH:
            # The optional server-to-client stream: this server has none.
            CALL_LOG.record("GET", self.route, None, self.headers)
            self._send_error(HTTPStatus.METHOD_NOT_ALLOWED, "No event stream on this endpoint")
        else:
            CALL_LOG.record("GET", self.route, None, self.headers)
            self._send_error(HTTPStatus.NOT_FOUND, f"Unknown path: {self.route}")

    def do_DELETE(self) -> None:
        if self.route == "/__calls":
            self._send_json(HTTPStatus.OK, {"cleared": CALL_LOG.clear()})
        elif self.route == MCP_PATH:
            # End of an MCP session; there is no session state to drop.
            CALL_LOG.record("DELETE", self.route, None, self.headers)
            self._send_json(HTTPStatus.OK, {})
        else:
            CALL_LOG.record("DELETE", self.route, None, self.headers)
            self._send_error(HTTPStatus.NOT_FOUND, f"Unknown path: {self.route}")

    def do_POST(self) -> None:
        try:
            request = self._read_json_object()
        except RequestBodyError as error:
            if error.body_unread:
                self.close_connection = True
            self._send_error(error.status, error.message)
            return

        if self.route == "/v1/chat/completions":
            self._handle_chat_completion(request)
        elif self.route == "/v1/embeddings":
            time.sleep(EMBEDDINGS_DELAY.seconds)
            self._send_json(HTTPStatus.OK, build_embeddings(request))
        elif self.route == MCP_PATH:
            self._handle_mcp(request)
        else:
            self._send_error(HTTPStatus.NOT_FOUND, f"Unknown path: {self.route}")

    def do_PUT(self) -> None:
        # The setting comes in the query string, so no body is read: close the connection in
        # case a client sent one anyway.
        self.close_connection = True
        if self.route != EMBEDDINGS_DELAY_PATH:
            CALL_LOG.record("PUT", self.route, None, self.headers)
            self._send_error(HTTPStatus.NOT_FOUND, f"Unknown path: {self.route}")
            return
        raw_seconds = parse_qs(urlsplit(self.path).query).get("seconds", [""])[-1]
        try:
            seconds = float(raw_seconds)
            if not 0 <= seconds <= MAX_EMBEDDINGS_DELAY_SECONDS:
                raise ValueError
        except ValueError:
            self._send_error(
                HTTPStatus.BAD_REQUEST,
                f"seconds must be a number from 0 to {MAX_EMBEDDINGS_DELAY_SECONDS:g}, "
                f"got {raw_seconds!r}",
            )
            return
        EMBEDDINGS_DELAY.seconds = seconds
        self._send_json(HTTPStatus.OK, {"seconds": seconds})

    def _read_json_object(self) -> dict:
        """Read and record the POST body; it must be a `Content-Length` JSON object."""
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            CALL_LOG.record("POST", self.route, None, self.headers)
            raise RequestBodyError(
                HTTPStatus.LENGTH_REQUIRED, "Chunked request bodies are not supported", True
            )

        raw_length = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_length)
            if length < 0:
                raise ValueError
        except ValueError:
            CALL_LOG.record("POST", self.route, None, self.headers)
            raise RequestBodyError(
                HTTPStatus.BAD_REQUEST, f"Invalid Content-Length: {raw_length!r}", True
            ) from None

        raw_body = self.rfile.read(length)
        try:
            request = json.loads(raw_body or b"{}")
        except json.JSONDecodeError as error:
            CALL_LOG.record("POST", self.route, raw_body.decode("utf-8", errors="replace"), self.headers)
            raise RequestBodyError(
                HTTPStatus.BAD_REQUEST, f"Invalid JSON body: {error}", False
            ) from None

        CALL_LOG.record("POST", self.route, request, self.headers)
        if not isinstance(request, dict):
            raise RequestBodyError(
                HTTPStatus.BAD_REQUEST,
                f"JSON body must be an object, got {type(request).__name__}",
                False,
            )
        return request

    def _handle_chat_completion(self, request: dict) -> None:
        reply = plan_reply(request)
        if request.get("stream"):
            self._send_stream(build_stream_chunks(request, reply))
        else:
            self._send_json(HTTPStatus.OK, build_completion(request, reply))

    def _handle_mcp(self, request: dict) -> None:
        status, body = plan_mcp_reply(request)
        if body is None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._send_json(status, body, extra_headers={"Mcp-Session-Id": MCP_SESSION_ID})

    def _send_stream(self, chunks: list[dict]) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        # No Content-Length on a stream: closing the connection marks its end.
        self.send_header("Connection", "close")
        self.end_headers()
        for chunk in chunks:
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode("utf-8"))
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True

    def _send_json(
        self, status: HTTPStatus, payload: object, extra_headers: dict[str, str] | None = None
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, status: HTTPStatus, message: str) -> None:
        self._send_json(status, {"error": {"message": message, "code": status.value}})

    def log_message(self, format: str, *args: object) -> None:
        print(f"[mock-llm] {self.address_string()} {format % args}", flush=True)


def main() -> None:
    port = int(os.environ.get("MOCK_LLM_PORT", DEFAULT_PORT))
    server = ThreadingHTTPServer(("0.0.0.0", port), MockLLMHandler)
    print(f"[mock-llm] listening on 0.0.0.0:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
