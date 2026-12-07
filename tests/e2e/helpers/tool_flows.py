"""Run an agent that calls one tool, and read the tool call back from the session.

A Start -> Task (agent) -> End flow whose task instruction carries the mock LLM's
`CALL_TOOL <tool_name> <json-arguments>` marker (see mock_llm/server.py). The mock answers it
with a call to that tool; the tool runs (sandbox for a python tool, the MCP server for an MCP
tool); the mock then answers `ANSWER: <tool result>`, so the tool's output reaches the
session's `variables.answer` only through the tool.

The task node's `surface_list` is set explicitly: an agent's default surfaces are not applied
at run time (see helpers/payloads.py).
"""

import base64
import functools
import json
import uuid
from dataclasses import dataclass

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import (
    CreatedFlow,
    assert_session_ended,
    create_flow,
    run_flow_and_wait,
    runtime_name_of,
    wait_for_graph_end,
)
from helpers.mock_llm import CHAT_COMPLETIONS_PATH, MockLlmClient

# A python tool run is a sandbox round trip, an MCP tool run two (describe, then call).
RUN_TIMEOUT_SECONDS = 180
# Django writes buffered messages to the database every ~3 s.
MESSAGES_TIMEOUT_SECONDS = 30
TOOL_AGENT_INSTRUCTION = "Call the requested tool and answer with its result."


@dataclass(frozen=True)
class ToolRun:
    """One finished run of a tool flow: the session, its messages and the flow's task node name."""

    flow: CreatedFlow
    session_id: int
    session: dict
    messages: list[dict]

    @property
    def answer(self) -> str:
        return self.session["status_data"]["variables"]["answer"]

    def tool_events(self, event: str) -> list[dict]:
        """`data` of the task node's `tool_call` / `tool_result` stream messages, in order."""
        task_name = runtime_name_of(self.flow, "task_node_list")
        return [
            message["message_data"]["data"]
            for message in self.messages
            if message["name"] == task_name
            and message["message_data"].get("message_type") == "task_node_stream"
            and message["message_data"].get("event") == event
        ]


def create_tool_agent(client: ApiClient, llm_config_id: int) -> dict:
    return client.post(
        "/api/agent-definitions/",
        json={
            "name": f"e2e-tool-agent-{unique_suffix()}",
            "instruction_list": [{"name": "main", "content": TOOL_AGENT_INSTRUCTION}],
            "llm_config": llm_config_id,
            "max_execution_time": 120,
        },
        expect=201,
    ).json()


def encoded_arguments(arguments: dict) -> str:
    """Tool-call arguments in the mock marker's brace-free form: `b64:<base64 of the JSON>`."""
    return "b64:" + base64.b64encode(json.dumps(arguments).encode()).decode("ascii")


def tool_flow_save_payload(
    graph_id: int,
    save_version: int,
    *,
    agent_definition_id: int,
    surface_ids: list[int],
    tool_name: str,
    arguments: dict,
) -> dict:
    """Bulk-save body: Start -> Task on the agent with the surfaces -> End.

    The arguments travel base64-encoded in the instruction (`b64:` form of the mock's marker): a
    task's instructions read `{name}` as a variable placeholder, and a Start variable holding the
    JSON text loses its braces on the way. The task writes the agent's final answer text to
    `variables.answer`.
    """
    start_temp_id = str(uuid.uuid4())
    task_temp_id = str(uuid.uuid4())
    end_temp_id = str(uuid.uuid4())
    return {
        "save_version": save_version,
        "start_node_list": [
            {
                "temp_id": start_temp_id,
                "graph": graph_id,
                "variables": {},
            }
        ],
        "task_node_list": [
            {
                "temp_id": task_temp_id,
                "graph": graph_id,
                "node_name": "e2e_tool_task",
                "agent_definition": agent_definition_id,
                "surface_list": surface_ids,
                "instructions": f"CALL_TOOL {tool_name} {encoded_arguments(arguments)}",
                "output_variable_path": "variables.answer",
            }
        ],
        "end_node_list": [
            {"temp_id": end_temp_id, "graph": graph_id, "output_map": {"answer": "variables.answer"}}
        ],
        "edge_list": [
            {"graph": graph_id, "start_temp_id": start_temp_id, "end_temp_id": task_temp_id},
            {"graph": graph_id, "start_temp_id": task_temp_id, "end_temp_id": end_temp_id},
        ],
    }


def create_tool_flow(
    client: ApiClient,
    *,
    agent_definition_id: int,
    surface_ids: list[int],
    tool_name: str,
    arguments: dict,
) -> CreatedFlow:
    return create_flow(
        client,
        f"e2e-tool-flow-{unique_suffix()}",
        functools.partial(
            tool_flow_save_payload,
            agent_definition_id=agent_definition_id,
            surface_ids=surface_ids,
            tool_name=tool_name,
            arguments=arguments,
        ),
    )


def run_tool_flow(client: ApiClient, flow: CreatedFlow) -> ToolRun:
    """Run the flow to `end` and read the finished session and its messages."""
    run = run_flow_and_wait(client, flow.graph_id, {}, RUN_TIMEOUT_SECONDS)
    session = client.get(f"/api/sessions/{run.session_id}/").json()
    assert_session_ended(client, run.session_id, session["status"])
    messages = wait_for_graph_end(client, run.session_id, MESSAGES_TIMEOUT_SECONDS)
    return ToolRun(flow, run.session_id, session, messages)


def message_text(content: object) -> str:
    """OpenAI message content: a string or a list of `{"type": "text", "text": ...}` parts."""
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content or "")


def chat_calls_offering(mock_llm: MockLlmClient, marker: int, tool_name: str) -> list[dict]:
    """Chat completion calls since `marker` whose `tools` offer a function called `tool_name`."""
    return [
        call
        for call in mock_llm.calls_since(marker, CHAT_COMPLETIONS_PATH)
        if tool_name in [tool["function"]["name"] for tool in call["body"].get("tools") or []]
    ]


def tool_description_offered(call: dict, tool_name: str) -> str:
    [tool] = [tool for tool in call["body"]["tools"] if tool["function"]["name"] == tool_name]
    return tool["function"]["description"]


def tool_messages_of(calls: list[dict]) -> list[str]:
    """Text of every `role: tool` message the mock received in `calls`."""
    return [
        message_text(message.get("content"))
        for call in calls
        for message in call["body"].get("messages", [])
        if message.get("role") == "tool"
    ]


@dataclass(frozen=True)
class ObservedToolRun:
    """A finished run plus the chat requests the mock LLM received for it that offered the tool."""

    run: ToolRun
    chat_calls: list[dict]


def run_observed_tool_flow(
    client: ApiClient, mock_llm: MockLlmClient, flow: CreatedFlow, offered_tool_name: str
) -> ObservedToolRun:
    """Run the flow; keep the chat requests offering `offered_tool_name` made since it started.

    The mock's call log is shared and never cleared, so the position taken before the run
    bounds what belongs to it; the tool name (unique per test) separates overlapping runs.
    """
    marker = mock_llm.marker()
    run = run_tool_flow(client, flow)
    return ObservedToolRun(run, chat_calls_offering(mock_llm, marker, offered_tool_name))
