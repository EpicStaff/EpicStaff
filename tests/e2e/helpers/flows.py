"""Create flow A and run flows to a terminal status (shared by warm-up, flow, SSE, load tests)."""

import time
from collections.abc import Callable
from dataclasses import dataclass

from helpers.api import ApiClient
from helpers.payloads import python_flow_save_payload
from helpers.polling import (
    SESSION_POLL_INTERVAL_SECONDS,
    fetch_session_messages,
    poll,
    session_diagnostics,
    wait_for_session_status,
)

GRAPH_TIME_TO_LIVE_SECONDS = 600


@dataclass(frozen=True)
class CreatedFlow:
    """Response bodies of `POST /api/graphs/` and of the bulk save that follows it."""

    created: dict
    saved: dict

    @property
    def graph_id(self) -> int:
        return self.created["id"]


@dataclass(frozen=True)
class FlowRun:
    session_id: int
    status: str
    run_seconds: float
    run_session_body: dict


def runtime_node_name(node: dict) -> str:
    """The name a node's session messages carry: `"<node_name> #<node_number> #<node id>"`.

    Mirrors Django's `utils.graph_utils.runtime_node_name`: the graph-scoped number is
    left out for unnumbered nodes, and the global id keeps same-named nodes apart.
    """
    node_number = node.get("node_number")
    label = node["node_name"] if node_number is None else f"{node['node_name']} #{node_number}"
    return f"{label} #{node['id']}"


def runtime_name_of(flow: CreatedFlow, node_list: str) -> str:
    """Runtime name of the only node in `node_list` (e.g. `"task_node_list"`) of a saved flow."""
    [node] = flow.saved[node_list]
    return runtime_node_name(node)


def create_flow(
    client: ApiClient,
    name: str,
    build_payload: Callable[[int, int], dict],
    time_to_live: int = GRAPH_TIME_TO_LIVE_SECONDS,
) -> CreatedFlow:
    """Create a graph and bulk-save `build_payload(graph_id, save_version)` into it.

    `time_to_live` is the lifetime in seconds every session of the flow gets.
    """
    created = client.post(
        "/api/graphs/",
        json={"name": name, "time_to_live": time_to_live},
        expect=201,
    ).json()
    saved = client.post(
        f"/api/graphs/{created['id']}/save/",
        json=build_payload(created["id"], created["save_version"]),
    ).json()
    return CreatedFlow(created, saved)


def create_python_flow(client: ApiClient, name: str) -> CreatedFlow:
    """Create flow A: Start -> Python `a + b` -> End."""
    return create_flow(client, name, python_flow_save_payload)


def start_session(client: ApiClient, graph_id: int, variables: dict) -> dict:
    """POST /api/run-session/; return its body (`{"session_id": int}`).

    A 201 does not mean the run started: a failed listener gate already stores the session
    as `error`. Callers check the status.
    """
    return client.post(
        "/api/run-session/", json={"graph_id": graph_id, "variables": variables}, expect=201
    ).json()


def run_flow_and_wait(client: ApiClient, graph_id: int, variables: dict, timeout: float) -> FlowRun:
    """Start a session and poll it to a terminal status. `run_seconds` covers both."""
    started = time.monotonic()
    body = start_session(client, graph_id, variables)
    status = wait_for_session_status(client, body["session_id"], timeout)
    return FlowRun(body["session_id"], status, time.monotonic() - started, body)


def assert_session_ended(client: ApiClient, session_id: int, status: str) -> None:
    assert status == "end", (
        f"session {session_id} ended with {status!r}\n{session_diagnostics(client, session_id)}"
    )


def wait_for_graph_end(client: ApiClient, session_id: int, timeout: float) -> list[dict]:
    """Poll the session's messages until the `graph_end` row is stored; return them all.

    Django flushes buffered messages to the database every ~3 s, so they lag behind `end`.
    """
    return poll(
        lambda: fetch_session_messages(client, session_id),
        lambda messages: any(
            message["message_data"].get("message_type") == "graph_end" for message in messages
        ),
        timeout=timeout,
        interval=SESSION_POLL_INTERVAL_SECONDS,
        describe=f"the graph_end message of session {session_id}",
        diagnostics=lambda: session_diagnostics(client, session_id),
    )
