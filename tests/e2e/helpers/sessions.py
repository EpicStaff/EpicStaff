"""Session list reads, a flow that can end either way, and flow bin steps shared by the session tests."""

import uuid

from helpers.api import ApiClient, page_results
from helpers.flows import CreatedFlow, create_flow
from helpers.payloads import python_flow_save_payload

FAILURE_MESSAGE = "e2e deliberate failure"
# Input `a` below zero makes the node raise; otherwise it adds.
SELECTIVE_FAILURE_CODE = (
    "def main(a, b):\n"
    "    if a < 0:\n"
    f"        raise ValueError({FAILURE_MESSAGE!r})\n"
    '    return {"sum": a + b}\n'
)
TELEGRAM_NODE_NAME = "e2e_session_telegram"
TELEGRAM_TEXT_VARIABLE = "user_text"
LIST_LIMIT = 1000


def selective_failure_flow_save_payload(graph_id: int, save_version: int) -> dict:
    """Flow A whose Python node raises when `a` is negative: one flow, sessions that end or fail."""
    payload = python_flow_save_payload(graph_id, save_version)
    payload["python_node_list"][0]["python_code"]["code"] = SELECTIVE_FAILURE_CODE
    return payload


def telegram_flow_save_payload(graph_id: int, save_version: int) -> dict:
    """Telegram trigger node (the entrypoint, no Start node) -> End: a test run starts it as `telegram`."""
    trigger_temp_id = str(uuid.uuid4())
    end_temp_id = str(uuid.uuid4())
    variable_path = f"variables.{TELEGRAM_TEXT_VARIABLE}"
    return {
        "save_version": save_version,
        "telegram_trigger_node_list": [
            {
                "temp_id": trigger_temp_id,
                "graph": graph_id,
                "node_name": TELEGRAM_NODE_NAME,
                "fields": [{"parent": "message", "field_name": "text", "variable_path": variable_path}],
                "test_payload": {},
            }
        ],
        "end_node_list": [
            {
                "temp_id": end_temp_id,
                "graph": graph_id,
                "output_map": {TELEGRAM_TEXT_VARIABLE: variable_path},
            }
        ],
        "edge_list": [{"graph": graph_id, "start_temp_id": trigger_temp_id, "end_temp_id": end_temp_id}],
    }


def create_selective_failure_flow(client: ApiClient, name: str) -> CreatedFlow:
    return create_flow(client, name, selective_failure_flow_save_payload)


def start_telegram_test_run(client: ApiClient, flow: CreatedFlow, text: str) -> int:
    """Start the Telegram flow from its node as a test run; return the session id."""
    [node] = flow.saved["telegram_trigger_node_list"]
    return client.post(
        "/api/run-session/test/",
        json={
            "graph_id": flow.graph_id,
            "node_type": "telegram-trigger",
            "node_id": node["id"],
            "payload": {"update_id": 1, "message": {"text": text}},
        },
        expect=201,
    ).json()["session_id"]


def list_sessions(client: ApiClient, **filters: object) -> list[dict]:
    """The light session rows (`GET /api/sessions/?detailed=false`) the filters select, up to LIST_LIMIT."""
    return page_results(
        client.get("/api/sessions/", params={"detailed": "false", "limit": LIST_LIMIT, **filters}).json()
    )


def listed_ids(client: ApiClient, **filters: object) -> set[int]:
    return {session["id"] for session in list_sessions(client, **filters)}


def delete_flow(client: ApiClient, graph_id: int) -> None:
    """Move a flow to the recycle bin (the flow answers 404 afterwards)."""
    client.delete(f"/api/graphs/{graph_id}/", expect=(200, 204))
    client.get(f"/api/graphs/{graph_id}/", expect=404)


def restore_flow(client: ApiClient, graph_id: int) -> None:
    client.post(f"/api/graphs/{graph_id}/restore/", expect=200)
    client.get(f"/api/graphs/{graph_id}/")

