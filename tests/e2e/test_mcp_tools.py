"""MCP tools: the config API, and an agent calling a tool of a remote MCP server through a surface.

Why: an MCP tool is a pointer to someone else's server. Django stores it, and the agent service
connects at run time, reads the tool's description and schema from the server (and cleans them
before they reach the model), calls the tool and returns its output. There is no describe
endpoint in Django: the description is fetched by the agent per run (and cached for a while).

The remote server is the stub MCP endpoint of mock-llm (`POST /mcp`, streamable HTTP with plain
JSON answers; contract in mock_llm/server.py). It offers one tool, `e2e_echo`, that answers
`mcp-echo:<text>`; its description holds control characters and is longer than 1024 characters.
The agent runs on mock-llm too: the task instruction carries `CALL_TOOL e2e_echo <json>`, the mock
answers with that tool call and then `ANSWER: <tool result>`, so `mcp-echo:<text>` reaches the
session's `variables.answer` only through the MCP server. The mock's call log shows the JSON-RPC
methods the agent sent and, for a tool with an auth secret, a fingerprint of its Authorization
header.

Facts from src/agent/app/tools/mcp: the transport is streamable HTTP for any URL that does not
hold `/sse`; the description the model sees is `[external MCP tool description] ` plus the server's
text with control characters removed and cut to 1024 characters.
"""

import hashlib
from dataclasses import dataclass

import pytest

from helpers.api import ApiClient, assert_error, assert_field_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.mcp_tools import MCP_TOOL_NAME, MCP_TOOLS_PATH, create_mcp_tool, mcp_tool_body
from helpers.mock_llm import MockLlmClient
from helpers.polling import session_diagnostics
from helpers.python_tools import create_surface
from helpers.redaction import Secret, register_secret
from helpers.tool_flows import (
    ObservedToolRun,
    create_tool_flow,
    run_observed_tool_flow,
    tool_description_offered,
    tool_messages_of,
)

MCP_PATH = "/mcp"
ECHO_PREFIX = "mcp-echo:"
EXTERNAL_DESCRIPTION_PREFIX = "[external MCP tool description] "
MAX_DESCRIPTION_CHARS = 1024


@dataclass(frozen=True)
class McpRun:
    """A finished tool run and the JSON-RPC requests the stub MCP server received during it."""

    observed: ObservedToolRun
    mcp_requests: list[dict]

    @property
    def run(self):
        return self.observed.run

    @property
    def chat_calls(self) -> list[dict]:
        return self.observed.chat_calls


def mcp_requests_since(mock_llm: MockLlmClient, marker: int) -> list[dict]:
    return [
        call
        for call in mock_llm.calls_since(marker, MCP_PATH)
        if call["method"] == "POST" and isinstance(call["body"], dict)
    ]


def rpc_methods(calls: list[dict]) -> list[str]:
    return [call["body"].get("method") for call in calls]


# Config API


def test_mcp_tool_is_created_read_updated_and_deleted(tools_client: ApiClient) -> None:
    body = mcp_tool_body()
    created = tools_client.post(MCP_TOOLS_PATH, json=body, expect=201).json()
    assert created["name"] == body["name"]
    assert created["transport"] == body["transport"]
    assert created["tool_name"] == MCP_TOOL_NAME
    assert created["timeout"] == 30
    assert created["labels"] == []
    path = f"{MCP_TOOLS_PATH}{created['id']}/"
    assert tools_client.get(path).json()["id"] == created["id"]
    listed = page_results(tools_client.get(MCP_TOOLS_PATH, params={"name": body["name"]}).json())
    assert [tool["id"] for tool in listed] == [created["id"]]
    updated = tools_client.patch(path, json={"timeout": 45, "init_timeout": 5}).json()
    assert (updated["timeout"], updated["init_timeout"]) == (45, 5)
    assert updated["name"] == body["name"]
    tools_client.delete(path, expect=204)
    assert_error(tools_client.get(path, expect=None), 404, "not_found")


@pytest.mark.parametrize(
    "transport",
    ["ftp://mock-llm/mcp", "/usr/bin/server.py", "HTTP://mock-llm:8080/mcp", "http://"],
    ids=["other_scheme", "local_path", "uppercase_scheme", "no_host"],
)
def test_transport_must_be_an_http_url_with_a_host(tools_client: ApiClient, transport: str) -> None:
    response = tools_client.post(MCP_TOOLS_PATH, json=mcp_tool_body(transport=transport), expect=None)
    assert_field_error(response, 400, "transport", "invalid_transport")


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("timeout", 0, "min_value"),
        ("timeout", 1801, "max_value"),
        ("init_timeout", 0, "min_value"),
        ("init_timeout", 121, "max_value"),
    ],
    ids=["timeout_low", "timeout_high", "init_low", "init_high"],
)
def test_timeouts_must_stay_in_range(tools_client: ApiClient, field: str, value: int, code: str) -> None:
    response = tools_client.post(MCP_TOOLS_PATH, json=mcp_tool_body(**{field: value}), expect=None)
    assert_field_error(response, 400, field, code)


def test_name_is_unique_in_the_organization(tools_client: ApiClient) -> None:
    existing = create_mcp_tool(tools_client)
    response = tools_client.post(MCP_TOOLS_PATH, json=mcp_tool_body(name=existing["name"]), expect=None)
    assert_field_error(response, 400, "name", "unique")


def test_other_organization_does_not_see_the_mcp_tool(
    tools_client: ApiClient, other_org_superadmin_client: ApiClient
) -> None:
    tool = create_mcp_tool(tools_client)
    path = f"{MCP_TOOLS_PATH}{tool['id']}/"
    assert_error(other_org_superadmin_client.get(path, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.patch(path, json={"timeout": 5}, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.delete(path, expect=None), 404, "not_found")
    surface_body = {
        "name": f"e2e-foreign-mcp-{unique_suffix()}",
        "mcp_tools": [{"mcp_tool": tool["id"], "mode": "allow"}],
    }
    refused = other_org_superadmin_client.post("/api/surfaces/", json=surface_body, expect=None)
    assert_field_error(refused, 400, "mcp_tools.0.mcp_tool", "does_not_exist")


def test_surface_connects_an_mcp_tool_and_refuses_a_duplicate(tools_client: ApiClient) -> None:
    tool = create_mcp_tool(tools_client)
    entry = {"mcp_tool": tool["id"], "mode": "allow"}
    surface = create_surface(tools_client, mcp_tools=[entry])
    assert surface["mcp_tools"] == [entry]
    duplicate = tools_client.post(
        "/api/surfaces/",
        json={"name": f"e2e-duplicate-mcp-{unique_suffix()}", "mcp_tools": [entry, entry]},
        expect=None,
    )
    error = assert_field_error(duplicate, 400, "mcp_tools", "surface_invalid")
    assert "Duplicate mcp_tool ids" in error["detail"]


# An agent calling the remote tool


@pytest.fixture(scope="module")
def mcp_secret_value() -> Secret:
    return register_secret(f"e2e-mcp-auth-{unique_suffix()}{unique_suffix()}")


@pytest.fixture(scope="module")
def mcp_secret(tools_client: ApiClient, mcp_secret_value: Secret) -> dict:
    return tools_client.post(
        "/api/secrets/",
        json={"name": f"e2e_mcp_auth_{unique_suffix()}", "value": mcp_secret_value},
        expect=201,
    ).json()


def run_mcp_flow(
    client: ApiClient, mock_llm: MockLlmClient, agent: dict, mcp_tool: dict, echoed_text: str
) -> McpRun:
    """Run an agent that calls `mcp_tool` through a surface of its own."""
    surface = create_surface(client, mcp_tools=[{"mcp_tool": mcp_tool["id"], "mode": "allow"}])
    flow = create_tool_flow(
        client,
        agent_definition_id=agent["id"],
        surface_ids=[surface["id"]],
        tool_name=MCP_TOOL_NAME,
        arguments={"text": echoed_text},
    )
    marker = mock_llm.marker()
    observed = run_observed_tool_flow(client, mock_llm, flow, MCP_TOOL_NAME)
    return McpRun(observed, mcp_requests_since(mock_llm, marker))


@pytest.fixture(scope="module")
def plain_text() -> str:
    return f"plain-{unique_suffix()}"


@pytest.fixture(scope="module")
def plain_mcp_run(
    tools_client: ApiClient, mock_llm: MockLlmClient, tool_agent: dict, plain_text: str
) -> McpRun:
    return run_mcp_flow(tools_client, mock_llm, tool_agent, create_mcp_tool(tools_client), plain_text)


@pytest.fixture(scope="module")
def authenticated_text() -> str:
    return f"authenticated-{unique_suffix()}"


@pytest.fixture(scope="module")
def authenticated_mcp_run(
    tools_client: ApiClient,
    mock_llm: MockLlmClient,
    tool_agent: dict,
    mcp_secret: dict,
    authenticated_text: str,
) -> McpRun:
    tool = create_mcp_tool(tools_client, auth_secret_id=mcp_secret["id"])
    return run_mcp_flow(tools_client, mock_llm, tool_agent, tool, authenticated_text)


def test_answer_carries_the_remote_tool_result(
    tools_client: ApiClient, plain_mcp_run: McpRun, plain_text: str
) -> None:
    assert f"{ECHO_PREFIX}{plain_text}" in plain_mcp_run.run.answer, session_diagnostics(
        tools_client, plain_mcp_run.run.session_id
    )


def test_tool_call_and_result_are_recorded_in_the_session(plain_mcp_run: McpRun, plain_text: str) -> None:
    [call] = plain_mcp_run.run.tool_events("tool_call")
    assert call["name"] == MCP_TOOL_NAME
    assert plain_text in call["arguments"]
    [result] = plain_mcp_run.run.tool_events("tool_result")
    assert result["is_error"] is False
    assert result["content"] == f"{ECHO_PREFIX}{plain_text}"


def test_model_received_the_remote_result(plain_mcp_run: McpRun, plain_text: str) -> None:
    # The agent wraps a tool's result in an "untrusted content" envelope before the model sees it.
    expected = f"{ECHO_PREFIX}{plain_text}"
    assert any(expected in message for message in tool_messages_of(plain_mcp_run.chat_calls))


def test_the_stub_server_saw_the_handshake_listing_and_call(plain_mcp_run: McpRun, plain_text: str) -> None:
    methods = rpc_methods(plain_mcp_run.mcp_requests)
    assert {"initialize", "tools/list", "tools/call"} <= set(methods), methods
    assert methods.index("initialize") < methods.index("tools/list") < methods.index("tools/call")
    [call] = [request for request in plain_mcp_run.mcp_requests if request["body"].get("method") == "tools/call"]
    # The client adds its own `_meta` (a progress token) next to the call's name and arguments.
    params = call["body"]["params"]
    assert (params["name"], params["arguments"]) == (MCP_TOOL_NAME, {"text": plain_text}), params


def test_remote_description_is_cleaned_before_it_reaches_the_model(plain_mcp_run: McpRun) -> None:
    """The server's text has ESC and BEL characters and is over 1024 characters long."""
    assert plain_mcp_run.chat_calls, "no chat request offered the MCP tool"
    description = tool_description_offered(plain_mcp_run.chat_calls[0], MCP_TOOL_NAME)
    assert description.startswith(f"{EXTERNAL_DESCRIPTION_PREFIX}Echo the given text.")
    assert all(ord(character) >= 0x20 and ord(character) != 0x7F for character in description)
    assert len(description) == len(EXTERNAL_DESCRIPTION_PREFIX) + MAX_DESCRIPTION_CHARS


def test_remote_input_schema_reaches_the_model(plain_mcp_run: McpRun) -> None:
    [tool] = [
        tool for tool in plain_mcp_run.chat_calls[0]["body"]["tools"] if tool["function"]["name"] == MCP_TOOL_NAME
    ]
    parameters = tool["function"]["parameters"]
    assert set(parameters["properties"]) == {"text"}
    assert parameters["required"] == ["text"]


def test_tool_without_an_auth_secret_sends_no_authorization(plain_mcp_run: McpRun) -> None:
    assert plain_mcp_run.mcp_requests
    assert all("authorization_fingerprint" not in request for request in plain_mcp_run.mcp_requests)


def test_auth_secret_is_sent_as_a_bearer_token(
    tools_client: ApiClient,
    authenticated_mcp_run: McpRun,
    authenticated_text: str,
    mcp_secret_value: Secret,
) -> None:
    assert f"{ECHO_PREFIX}{authenticated_text}" in authenticated_mcp_run.run.answer, session_diagnostics(
        tools_client, authenticated_mcp_run.run.session_id
    )
    expected = hashlib.sha256(f"Bearer {mcp_secret_value}".encode()).hexdigest()[:12]
    requests = authenticated_mcp_run.mcp_requests
    assert requests
    assert {request.get("authorization_fingerprint") for request in requests} == {expected}
    # The log never holds the token itself.
    assert all(request["headers"]["authorization"] == "<redacted>" for request in requests)
