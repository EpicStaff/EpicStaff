"""A custom python tool, exposed on a surface, called by an agent and run in the sandbox.

Why: the tool path crosses four services (django builds the tool payload from the surface
connection, the agent offers it to the model, the model's call goes to the sandbox, and the result
returns to the model), and no other test runs it. The agent runs on mock-llm: the task instruction
carries `CALL_TOOL <tool_name> <json>`, the mock answers it with that tool call and then
`ANSWER: <tool result>` (see mock_llm/server.py), so the tool's output reaches the session's
`variables.answer` only through the sandbox run.

Two scenarios, one run each (the first run is repeated once to prove an edit):
- echo: the tool returns `echo-<2x>`; the surface connection renames it, rewords its description
  and the next run after an edit of the tool's code uses the new code;
- settings: one tool connected twice with different settings, one holding a secret marker that
  the sandbox resolves; the tool returns a digest of the secret, never the secret.
"""

import hashlib
import json

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow
from helpers.mock_llm import MockLlmClient
from helpers.polling import session_diagnostics
from helpers.python_tools import (
    ECHO_REPLACEMENT_CODE,
    SETTINGS_TOOL_CODE,
    SETTINGS_VARIABLES,
    connection,
    create_python_tool,
    create_surface,
    secret_marker,
)
from helpers.redaction import Secret, register_secret
from helpers.tool_flows import (
    ObservedToolRun,
    create_tool_flow,
    run_observed_tool_flow,
    run_tool_flow,
    tool_description_offered,
    tool_messages_of,
)

ARGUMENT = 21
CONNECTION_DESCRIPTION = "Doubles the number it is given, as the surface words it."


# Echo scenario


@pytest.fixture(scope="module")
def echo_names() -> dict[str, str]:
    suffix = unique_suffix()
    return {"tool": f"e2e-echo-{suffix}", "connection": f"double_it_{suffix}"}


@pytest.fixture(scope="module")
def echo_tool(tools_client: ApiClient, echo_names: dict[str, str]) -> dict:
    return create_python_tool(
        tools_client, name=echo_names["tool"], description="The tool's own description."
    )


@pytest.fixture(scope="module")
def echo_surface(tools_client: ApiClient, echo_tool: dict, echo_names: dict[str, str]) -> dict:
    return create_surface(
        tools_client,
        python_tools=[
            connection(
                echo_tool["id"], name=echo_names["connection"], description=CONNECTION_DESCRIPTION
            )
        ],
    )


@pytest.fixture(scope="module")
def echo_flow(
    tools_client: ApiClient, tool_agent: dict, echo_surface: dict, echo_names: dict[str, str]
) -> CreatedFlow:
    return create_tool_flow(
        tools_client,
        agent_definition_id=tool_agent["id"],
        surface_ids=[echo_surface["id"]],
        tool_name=echo_names["connection"],
        arguments={"x": ARGUMENT},
    )


@pytest.fixture(scope="module")
def echo_run(
    tools_client: ApiClient, mock_llm: MockLlmClient, echo_flow: CreatedFlow, echo_names: dict[str, str]
) -> ObservedToolRun:
    return run_observed_tool_flow(tools_client, mock_llm, echo_flow, echo_names["connection"])


def test_flow_attaches_the_surface_to_the_task(echo_flow: CreatedFlow, echo_surface: dict, tool_agent: dict) -> None:
    [task_node] = echo_flow.saved["task_node_list"]
    assert task_node["surface_list"] == [echo_surface["id"]]
    assert task_node["agent_definition"] == tool_agent["id"]


def test_answer_carries_the_sandbox_result(
    tools_client: ApiClient, echo_run: ObservedToolRun
) -> None:
    assert f"echo-{ARGUMENT * 2}" in echo_run.run.answer, session_diagnostics(
        tools_client, echo_run.run.session_id
    )


def test_tool_call_and_result_are_recorded_in_the_session(
    echo_run: ObservedToolRun, echo_names: dict[str, str]
) -> None:
    [call] = echo_run.run.tool_events("tool_call")
    assert call["name"] == echo_names["connection"]
    assert json.loads(call["arguments"]) == {"x": ARGUMENT}
    [result] = echo_run.run.tool_events("tool_result")
    assert result["name"] == echo_names["connection"]
    assert result["is_error"] is False
    assert f"echo-{ARGUMENT * 2}" in result["content"]


def test_agent_is_offered_the_connection_not_the_tool(
    echo_run: ObservedToolRun, echo_names: dict[str, str]
) -> None:
    """The model sees the connection's name and description, and only the agent's arguments."""
    assert echo_run.chat_calls, "no chat request offered the connection"
    call = echo_run.chat_calls[0]
    assert tool_description_offered(call, echo_names["connection"]) == CONNECTION_DESCRIPTION
    offered_names = [tool["function"]["name"] for tool in call["body"]["tools"]]
    assert echo_names["tool"] not in offered_names
    [offered] = [tool for tool in call["body"]["tools"] if tool["function"]["name"] == echo_names["connection"]]
    assert set(offered["function"]["parameters"]["properties"]) == {"x"}


def test_model_received_the_tool_result(echo_run: ObservedToolRun) -> None:
    assert any(f"echo-{ARGUMENT * 2}" in text for text in tool_messages_of(echo_run.chat_calls))


def test_next_run_uses_the_edited_code(
    tools_client: ApiClient, echo_tool: dict, echo_flow: CreatedFlow, echo_run: ObservedToolRun
) -> None:
    edited = tools_client.patch(
        f"/api/python-code-tool/{echo_tool['id']}/",
        json={"python_code": {"code": ECHO_REPLACEMENT_CODE, "entrypoint": "main"}},
    ).json()
    assert edited["python_code"]["code"] == ECHO_REPLACEMENT_CODE
    second = run_tool_flow(tools_client, echo_flow)
    assert f"echo-v2-{ARGUMENT * 3}" in second.answer, session_diagnostics(tools_client, second.session_id)
    # The first run keeps what it produced.
    assert f"echo-{ARGUMENT * 2}" in echo_run.run.answer
    assert "echo-v2" not in echo_run.run.answer


# Settings scenario


@pytest.fixture(scope="module")
def settings_secret_value() -> Secret:
    return register_secret(f"e2e-tool-secret-{unique_suffix()}{unique_suffix()}")


@pytest.fixture(scope="module")
def settings_names() -> dict[str, str]:
    suffix = unique_suffix()
    return {
        "tool": f"e2e-settings-{suffix}",
        "plain": f"plain_{suffix}",
        "secret": f"with_secret_{suffix}",
        "secret_name": f"e2e_tool_secret_{suffix}",
    }


@pytest.fixture(scope="module")
def settings_secret(tools_client: ApiClient, settings_names: dict[str, str], settings_secret_value: Secret) -> dict:
    return tools_client.post(
        "/api/secrets/",
        json={"name": settings_names["secret_name"], "value": settings_secret_value},
        expect=201,
    ).json()


@pytest.fixture(scope="module")
def settings_surface(
    tools_client: ApiClient, settings_names: dict[str, str], settings_secret: dict
) -> dict:
    tool = create_python_tool(
        tools_client,
        name=settings_names["tool"],
        code=SETTINGS_TOOL_CODE,
        variables=SETTINGS_VARIABLES,
    )
    return create_surface(
        tools_client,
        python_tools=[
            connection(
                tool["id"],
                name=settings_names["plain"],
                settings={"prefix": "plain-cfg", "token": "a-plain-token-value"},
            ),
            connection(
                tool["id"],
                name=settings_names["secret"],
                settings={"prefix": "secret-cfg", "token": secret_marker(settings_names["secret_name"])},
            ),
        ],
    )


@pytest.fixture(scope="module")
def settings_run(
    tools_client: ApiClient,
    mock_llm: MockLlmClient,
    tool_agent: dict,
    settings_surface: dict,
    settings_names: dict[str, str],
) -> ObservedToolRun:
    flow = create_tool_flow(
        tools_client,
        agent_definition_id=tool_agent["id"],
        surface_ids=[settings_surface["id"]],
        tool_name=settings_names["secret"],
        arguments={"x": ARGUMENT},
    )
    return run_observed_tool_flow(tools_client, mock_llm, flow, settings_names["secret"])


def test_surface_stores_the_marker_not_the_secret(
    tools_client: ApiClient, settings_surface: dict, settings_names: dict[str, str], settings_secret_value: Secret
) -> None:
    response = tools_client.get(f"/api/surfaces/{settings_surface['id']}/")
    assert settings_secret_value not in response.text
    connections = {entry["name"]: entry for entry in response.json()["python_tools"]}
    assert set(connections) == {settings_names["plain"], settings_names["secret"]}
    assert connections[settings_names["secret"]]["settings"] == {
        "prefix": "secret-cfg",
        "token": secret_marker(settings_names["secret_name"]),
    }
    assert connections[settings_names["plain"]]["settings"]["prefix"] == "plain-cfg"


def test_connection_settings_and_secret_marker_reach_the_sandbox(
    tools_client: ApiClient, settings_run: ObservedToolRun, settings_secret_value: Secret
) -> None:
    digest = hashlib.sha256(settings_secret_value.encode()).hexdigest()[:12]
    expected = f"secret-cfg-{digest}-{ARGUMENT * 2}"
    assert expected in settings_run.run.answer, session_diagnostics(tools_client, settings_run.run.session_id)


def test_the_secret_value_is_not_leaked_by_the_run(
    settings_run: ObservedToolRun, settings_secret_value: Secret
) -> None:
    transcript = json.dumps(settings_run.run.messages) + json.dumps(settings_run.run.session)
    assert settings_secret_value not in transcript
    assert settings_secret_value not in json.dumps(settings_run.chat_calls)


def test_each_connection_is_offered_under_its_own_name(
    settings_run: ObservedToolRun, settings_names: dict[str, str]
) -> None:
    offered = [tool["function"]["name"] for tool in settings_run.chat_calls[0]["body"]["tools"]]
    assert {settings_names["plain"], settings_names["secret"]} <= set(offered)
    assert settings_names["tool"] not in offered


def test_the_other_connection_runs_with_its_own_settings(
    tools_client: ApiClient,
    tool_agent: dict,
    settings_surface: dict,
    settings_names: dict[str, str],
    settings_run: ObservedToolRun,
) -> None:
    flow = create_tool_flow(
        tools_client,
        agent_definition_id=tool_agent["id"],
        surface_ids=[settings_surface["id"]],
        tool_name=settings_names["plain"],
        arguments={"x": ARGUMENT},
    )
    run = run_tool_flow(tools_client, flow)
    digest = hashlib.sha256(b"a-plain-token-value").hexdigest()[:12]
    assert f"plain-cfg-{digest}-{ARGUMENT * 2}" in run.answer, session_diagnostics(tools_client, run.session_id)
