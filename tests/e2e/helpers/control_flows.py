"""Save payloads and run helpers for the flow-control node tests.

Covers the decision table, the classification decision table, the key-value node, the
sub-flow node and persistent variables. Each builder returns the body of
`POST /api/graphs/<id>/save/`; `temp_id`s are fresh UUIDs and routing between nodes (a
condition group's next node, a table's default node) names a node by its temp id, which the
bulk save resolves to the saved node's id. Every branch node is a Python node that writes
its own name to `variables.route`, so a test reads the final variables to see which branch
ran, and the session messages to see which nodes executed.

`run_flow_to_end` is the one way these tests run a flow: it asserts the session ended and
waits for the buffered messages, so a test never reads a half-written trace.
"""

import uuid
from dataclasses import dataclass

from helpers.api import ApiClient
from helpers.flows import (
    CreatedFlow,
    assert_session_ended,
    run_flow_and_wait,
    runtime_node_name,
    wait_for_graph_end,
)

RUN_TIMEOUT_SECONDS = 180
# Django writes buffered messages to the database every ~3 s.
MESSAGES_TIMEOUT_SECONDS = 30
GRAPH_ORGANIZATIONS_PAGE_LIMIT = 1000

ROUTE_VARIABLE = "variables.route"
DECISION_TABLE_NAME = "e2e_decision_table"
CLASSIFICATION_TABLE_NAME = "e2e_classification_table"
KEY_VALUE_NODE_NAME = "e2e_key_value"
SUBGRAPH_NODE_NAME = "e2e_subgraph"
COUNTER_NODE_NAME = "e2e_counter"
CHILD_NODE_NAME = "e2e_child_sum"
CLASSIFICATION_PROMPT_KEY = "classify"
CLASSIFICATION_RESULT_VARIABLE = "classification"
# Recognised by the mock LLM (see mock_llm/server.py, rule 0b); the ticket text steers the label.
CLASSIFICATION_PROMPT = "E2E-CLASSIFY Classify the support ticket into billing, technical or other. TICKET: {ticket}"
CLASSIFICATION_SCHEMA = {
    "type": "object",
    "properties": {"category": {"type": "string"}},
    "required": ["category"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class FinishedRun:
    """A session that ended, with its full message trace."""

    session: dict
    messages: list[dict]

    @property
    def session_id(self) -> int:
        return self.session["id"]

    @property
    def final_variables(self) -> dict:
        return self.session["status_data"]["variables"]


def run_flow_to_end(
    client: ApiClient, graph_id: int, variables: dict, timeout: float = RUN_TIMEOUT_SECONDS
) -> FinishedRun:
    """Run a flow, assert it ended and wait until its `graph_end` message is stored."""
    run = run_flow_and_wait(client, graph_id, variables, timeout)
    session = client.get(f"/api/sessions/{run.session_id}/").json()
    assert_session_ended(client, run.session_id, session["status"])
    messages = wait_for_graph_end(client, run.session_id, MESSAGES_TIMEOUT_SECONDS)
    return FinishedRun(session, messages)


def messages_of_type(messages: list[dict], message_type: str, name: str | None = None) -> list[dict]:
    return [
        message
        for message in messages
        if message["message_data"].get("message_type") == message_type
        and (name is None or message["name"] == name)
    ]


def executed_python_node_names(messages: list[dict]) -> set[str]:
    """Runtime names of the Python nodes that ran (each writes one `python` message)."""
    return {message["name"] for message in messages_of_type(messages, "python")}


def runtime_names(flow: CreatedFlow, node_list: str) -> dict[str, str]:
    """Runtime name (as session messages carry it) of each node in `node_list`, by node name."""
    return {node["node_name"]: runtime_node_name(node) for node in flow.saved[node_list]}


def new_temp_id() -> str:
    return str(uuid.uuid4())


def edge(graph_id: int, start_temp_id: str, end_temp_id: str) -> dict:
    return {"graph": graph_id, "start_temp_id": start_temp_id, "end_temp_id": end_temp_id}


def start_node(graph_id: int, temp_id: str, variables: dict | None = None) -> dict:
    return {"temp_id": temp_id, "graph": graph_id, "variables": variables or {}}


def end_node(graph_id: int, temp_id: str, output_map: dict) -> dict:
    return {"temp_id": temp_id, "graph": graph_id, "output_map": output_map}


def python_node(
    graph_id: int,
    temp_id: str,
    name: str,
    code: str,
    *,
    input_map: dict | None = None,
    output_variable_path: str = ROUTE_VARIABLE,
) -> dict:
    return {
        "temp_id": temp_id,
        "graph": graph_id,
        "node_name": name,
        "input_map": input_map or {},
        "output_variable_path": output_variable_path,
        "python_code": {"code": code, "entrypoint": "main", "libraries": []},
    }


def marker_node(graph_id: int, temp_id: str, name: str) -> dict:
    """A Python node that writes its own name to `variables.route`."""
    return python_node(graph_id, temp_id, name, f'def main():\n    return "{name}"')


def decision_table_save_payload(graph_id: int, save_version: int) -> dict:
    """Start -> Decision table -> one of three marker nodes -> End.

    The table has a simple group `high` (`score >= 10`) and a complex group `negative`
    (`score < 0`), checked in that order; nothing matching routes to `between`.
    """
    start_id, table_id, end_id = new_temp_id(), new_temp_id(), new_temp_id()
    high_id, negative_id, between_id = new_temp_id(), new_temp_id(), new_temp_id()
    at_least_ten = {"condition_name": "at_least_ten", "order": 0, "condition": 'variables["score"] >= 10'}
    return {
        "save_version": save_version,
        "start_node_list": [start_node(graph_id, start_id)],
        "decision_table_node_list": [
            {
                "temp_id": table_id,
                "graph": graph_id,
                "node_name": DECISION_TABLE_NAME,
                "default_next_node_temp_id": between_id,
                "condition_groups": [
                    {
                        "group_name": "high",
                        "group_type": "simple",
                        "order": 0,
                        "conditions": [at_least_ten],
                        "next_node_temp_id": high_id,
                    },
                    {
                        "group_name": "negative",
                        "group_type": "complex",
                        "order": 1,
                        "expression": 'variables["score"] < 0',
                        "next_node_temp_id": negative_id,
                    },
                ],
            }
        ],
        "python_node_list": [
            marker_node(graph_id, high_id, "e2e_route_high"),
            marker_node(graph_id, negative_id, "e2e_route_negative"),
            marker_node(graph_id, between_id, "e2e_route_between"),
        ],
        "end_node_list": [end_node(graph_id, end_id, {"route": ROUTE_VARIABLE})],
        "edge_list": [
            edge(graph_id, start_id, table_id),
            edge(graph_id, high_id, end_id),
            edge(graph_id, negative_id, end_id),
            edge(graph_id, between_id, end_id),
        ],
    }


def classification_table_save_payload(
    graph_id: int,
    save_version: int,
    *,
    prompt_llm_config_id: int,
    fallback_llm_config_id: int | None = None,
) -> dict:
    """Start -> Classification decision table -> one of three marker nodes -> End.

    Row 0 has no expression: it always matches, asks the LLM (`CLASSIFICATION_PROMPT` with the
    run's `ticket`) and continues. The prompt's `category` field is mapped to
    `variables.category`; rows 1 and 2 route on it, and `other` is the default route.
    """
    start_id, table_id, end_id = new_temp_id(), new_temp_id(), new_temp_id()
    billing_id, technical_id, other_id = new_temp_id(), new_temp_id(), new_temp_id()
    return {
        "save_version": save_version,
        "start_node_list": [start_node(graph_id, start_id)],
        "classification_decision_table_node_list": [
            {
                "temp_id": table_id,
                "graph": graph_id,
                "node_name": CLASSIFICATION_TABLE_NAME,
                "fallback_llm_config": fallback_llm_config_id,
                "default_next_node_temp_id": other_id,
                "prompt_configs": [
                    {
                        "prompt_key": CLASSIFICATION_PROMPT_KEY,
                        "kind": "llm",
                        "prompt_text": CLASSIFICATION_PROMPT,
                        "llm_config": prompt_llm_config_id,
                        "output_schema": CLASSIFICATION_SCHEMA,
                        "result_variable": CLASSIFICATION_RESULT_VARIABLE,
                        "variable_mappings": {"category": "category"},
                    }
                ],
                "condition_groups": [
                    {
                        "group_name": "classify",
                        "order": 0,
                        "prompt_key": CLASSIFICATION_PROMPT_KEY,
                        "continue_flag": True,
                    },
                    {
                        "group_name": "billing",
                        "order": 1,
                        "expression": 'variables.category == "billing"',
                        "next_node_temp_id": billing_id,
                    },
                    {
                        "group_name": "technical",
                        "order": 2,
                        "expression": 'variables.category == "technical"',
                        "next_node_temp_id": technical_id,
                    },
                ],
            }
        ],
        "python_node_list": [
            marker_node(graph_id, billing_id, "e2e_route_billing"),
            marker_node(graph_id, technical_id, "e2e_route_technical"),
            marker_node(graph_id, other_id, "e2e_route_other"),
        ],
        "end_node_list": [end_node(graph_id, end_id, {"route": ROUTE_VARIABLE})],
        "edge_list": [
            edge(graph_id, start_id, table_id),
            edge(graph_id, billing_id, end_id),
            edge(graph_id, technical_id, end_id),
            edge(graph_id, other_id, end_id),
        ],
    }


def key_value_save_payload(
    graph_id: int,
    save_version: int,
    *,
    table_id: int,
    mode: str,
    entries: list[dict],
    output_map: dict,
) -> dict:
    """Start -> Key-value node -> End. `entries` take state paths (`variables.<name>`)."""
    start_id, node_id, end_id = new_temp_id(), new_temp_id(), new_temp_id()
    return {
        "save_version": save_version,
        "start_node_list": [start_node(graph_id, start_id)],
        "key_value_node_list": [
            {
                "temp_id": node_id,
                "graph": graph_id,
                "node_name": KEY_VALUE_NODE_NAME,
                "key_value_table": table_id,
                "mode": mode,
                "entries": entries,
            }
        ],
        "end_node_list": [end_node(graph_id, end_id, output_map)],
        "edge_list": [edge(graph_id, start_id, node_id), edge(graph_id, node_id, end_id)],
    }


def sum_child_save_payload(graph_id: int, save_version: int, *, code: str) -> dict:
    """Start -> Python (`code`, called with `a` and `b`) -> End, used as a sub-flow."""
    start_id, python_id, end_id = new_temp_id(), new_temp_id(), new_temp_id()
    return {
        "save_version": save_version,
        "start_node_list": [start_node(graph_id, start_id)],
        "python_node_list": [
            python_node(
                graph_id,
                python_id,
                CHILD_NODE_NAME,
                code,
                input_map={"a": "variables.a", "b": "variables.b"},
                output_variable_path="variables.result",
            )
        ],
        "end_node_list": [end_node(graph_id, end_id, {"result": "variables.result"})],
        "edge_list": [edge(graph_id, start_id, python_id), edge(graph_id, python_id, end_id)],
    }


def subgraph_parent_save_payload(graph_id: int, save_version: int, *, child_graph_id: int) -> dict:
    """Start -> Sub-flow node (child flow, `a` and `b` passed in) -> End.

    The child's final variables land in the parent's `variables.child`.
    """
    start_id, subgraph_id, end_id = new_temp_id(), new_temp_id(), new_temp_id()
    return {
        "save_version": save_version,
        "start_node_list": [start_node(graph_id, start_id)],
        "subgraph_node_list": [
            {
                "temp_id": subgraph_id,
                "graph": graph_id,
                "node_name": SUBGRAPH_NODE_NAME,
                "subgraph": child_graph_id,
                "input_map": {"a": "variables.a", "b": "variables.b"},
                "output_variable_path": "variables.child",
            }
        ],
        "end_node_list": [end_node(graph_id, end_id, {"child": "variables.child"})],
        "edge_list": [edge(graph_id, start_id, subgraph_id), edge(graph_id, subgraph_id, end_id)],
    }


def persistent_counter_save_payload(graph_id: int, save_version: int) -> dict:
    """Start (a counter at 0, declared persistent for the organization) -> Python (+1) -> End.

    A run ends with `variables.counter` one above the value it started with; the declared
    path is written back when the session ends and seeds the next run.
    """
    start_id, python_id, end_id = new_temp_id(), new_temp_id(), new_temp_id()
    start_variables = {"variables": {"counter": 0}, "persistent_variables": {"organization": ["counter"]}}
    return {
        "save_version": save_version,
        "start_node_list": [start_node(graph_id, start_id, start_variables)],
        "python_node_list": [
            python_node(
                graph_id,
                python_id,
                COUNTER_NODE_NAME,
                "def main(counter):\n    return counter + 1",
                input_map={"counter": "variables.counter"},
                output_variable_path="variables.counter",
            )
        ],
        "end_node_list": [end_node(graph_id, end_id, {"counter": "variables.counter"})],
        "edge_list": [edge(graph_id, start_id, python_id), edge(graph_id, python_id, end_id)],
    }


def stored_persistent_variables(client: ApiClient, graph_id: int) -> dict | None:
    """The flow's stored organization-level persistent variables, or None without a row."""
    offset = 0
    while True:
        body = client.get(
            "/api/graph-organizations/",
            params={"limit": GRAPH_ORGANIZATIONS_PAGE_LIMIT, "offset": offset},
        ).json()
        for row in body["results"]:
            if row["graph"] == graph_id:
                return row["persistent_variables"]
        offset += GRAPH_ORGANIZATIONS_PAGE_LIMIT
        if offset >= body["count"]:
            return None
