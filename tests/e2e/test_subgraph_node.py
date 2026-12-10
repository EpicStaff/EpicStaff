"""Sub-flow node end to end: a parent flow runs a child flow (Python sum) inside its own session.

The child runs inline in the parent's session; its messages carry the sub-flow execution id.
When the parent ends, Django turns each sub-flow run into a session of its own (`parent_session`
set, trigger `parent_flow`) holding the child's output. The node's `input_map` hands `a` and `b`
to the child, and its `output_variable_path` stores the child's final variables in the parent's
`variables.child`.

A child that raises fails the parent: the session ends in `error` and the Sub-flow node leaves an
error card (`subflow_failed`) in the parent's session; the session's status adds no error of its
own. No `graph_end` is written for such a run, and the sub-flow sessions are created from it, so
the failed run leaves no child session behind.
"""

import functools

import pytest

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.control_flows import (
    CHILD_NODE_NAME,
    SUBGRAPH_NODE_NAME,
    run_flow_to_end,
    runtime_names,
    subgraph_parent_save_payload,
    sum_child_save_payload,
    messages_of_type,
)
from helpers.flows import CreatedFlow, create_flow, run_flow_and_wait
from helpers.payloads import PYTHON_SUM_CODE
from helpers.polling import SESSION_POLL_INTERVAL_SECONDS, fetch_session_messages, poll, session_diagnostics

RUN_VARIABLES = {"a": 2, "b": 3}
FAILING_CODE = 'def main(a, b):\n    raise ValueError("child failed")'
CHILD_SESSIONS_TIMEOUT_SECONDS = 30
RUN_TIMEOUT_SECONDS = 180
MESSAGES_TIMEOUT_SECONDS = 30


def create_parent_with_child(client: ApiClient, child_code: str) -> tuple[CreatedFlow, CreatedFlow]:
    suffix = unique_suffix()
    child = create_flow(
        client, f"e2e-subgraph-child-{suffix}", functools.partial(sum_child_save_payload, code=child_code)
    )
    parent = create_flow(
        client,
        f"e2e-subgraph-parent-{suffix}",
        functools.partial(subgraph_parent_save_payload, child_graph_id=child.graph_id),
    )
    return parent, child


def child_sessions_of(client: ApiClient, child: CreatedFlow, parent_session_id: int) -> list[dict]:
    """The sessions of the child flow whose parent is the given session, once they exist."""

    def fetch() -> list[dict]:
        sessions = page_results(client.get("/api/sessions/", params={"graph_id": child.graph_id}).json())
        return [session for session in sessions if session["parent_session"] == parent_session_id]

    return poll(
        fetch,
        lambda sessions: len(sessions) >= 1,
        timeout=CHILD_SESSIONS_TIMEOUT_SECONDS,
        interval=SESSION_POLL_INTERVAL_SECONDS,
        describe=f"the child session of session {parent_session_id}",
        diagnostics=lambda: session_diagnostics(client, parent_session_id),
    )


@pytest.fixture(scope="module")
def sum_flows(user_client: ApiClient) -> tuple[CreatedFlow, CreatedFlow]:
    return create_parent_with_child(user_client, PYTHON_SUM_CODE)


def test_parent_saves_the_sub_flow_reference(sum_flows: tuple[CreatedFlow, CreatedFlow]) -> None:
    parent, child = sum_flows
    [node] = parent.saved["subgraph_node_list"]
    assert node["subgraph"] == child.graph_id
    assert node["input_map"] == {"a": "variables.a", "b": "variables.b"}
    assert node["output_variable_path"] == "variables.child"


def test_parent_ends_with_the_child_output_in_its_variables(
    user_client: ApiClient, sum_flows: tuple[CreatedFlow, CreatedFlow]
) -> None:
    parent, _ = sum_flows

    run = run_flow_to_end(user_client, parent.graph_id, RUN_VARIABLES)

    child_output = run.final_variables["child"]
    assert child_output["result"] == {"sum": 5}
    assert {key: child_output[key] for key in RUN_VARIABLES} == RUN_VARIABLES
    assert run.session["status_data"]["variables"]["a"] == 2
    node_name = runtime_names(parent, "subgraph_node_list")[SUBGRAPH_NODE_NAME]
    [start] = messages_of_type(run.messages, "subgraph_start", node_name)
    [finish] = messages_of_type(run.messages, "subgraph_finish", node_name)
    assert start["message_data"]["input"] == RUN_VARIABLES
    assert start["message_data"]["subgraph_id"] == sum_flows[1].graph_id
    assert finish["message_data"]["output"]["result"] == {"sum": 5}
    assert finish["message_data"]["subgraph_execution_id"] == start["message_data"]["subgraph_execution_id"]


def test_child_run_becomes_a_session_of_its_own(
    user_client: ApiClient, sum_flows: tuple[CreatedFlow, CreatedFlow]
) -> None:
    parent, child = sum_flows

    run = run_flow_to_end(user_client, parent.graph_id, RUN_VARIABLES)

    [child_session] = child_sessions_of(user_client, child, run.session_id)
    assert child_session["graph"] == child.graph_id
    assert child_session["status"] == "end"
    assert child_session["trigger"]["trigger_type"] == "parent_flow"
    assert child_session["variables"]["result"] == {"sum": 5}
    # The child's own messages are copied to it: its Python node ran there.
    child_messages = fetch_session_messages(user_client, child_session["id"])
    child_node_name = runtime_names(child, "python_node_list")[CHILD_NODE_NAME]
    assert [message["name"] for message in messages_of_type(child_messages, "python")] == [child_node_name]


def test_failing_child_ends_the_parent_in_error(user_client: ApiClient) -> None:
    parent, child = create_parent_with_child(user_client, FAILING_CODE)

    run = run_flow_and_wait(user_client, parent.graph_id, RUN_VARIABLES, RUN_TIMEOUT_SECONDS)

    assert run.status == "error", session_diagnostics(user_client, run.session_id)
    session = user_client.get(f"/api/sessions/{run.session_id}/").json()
    # The Sub-flow node's card reports the failure; the session's status repeats nothing.
    assert "error" not in session["status_data"], session["status_data"]
    # The parent's session records the subflow's start and the Sub-flow node's error card, and no
    # child session is created.
    messages = fetch_session_messages(user_client, run.session_id)
    assert [message["message_data"]["message_type"] for message in messages] == ["subgraph_start", "error"], messages
    subgraph_node_name = runtime_names(parent, "subgraph_node_list")[SUBGRAPH_NODE_NAME]
    [card_message] = messages_of_type(messages, "error", subgraph_node_name)
    assert card_message["message_data"]["error"]["code"] == "subflow_failed", card_message
    child_flow_sessions = page_results(user_client.get("/api/sessions/", params={"graph_id": child.graph_id}).json())
    assert [entry for entry in child_flow_sessions if entry["parent_session"] == run.session_id] == []
