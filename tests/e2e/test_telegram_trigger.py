"""Telegram trigger: a Telegram update, sent as a test run, reaches the flow through the node's fields.

Only the test-run path: Telegram itself cannot reach the e2e stack. A Telegram trigger needs a
public https address (an ngrok tunnel, or the direct provider with a public
WEBHOOK_PUBLIC_BASE_URL) and the bot is registered at the fixed api.telegram.org, so an update
posted by Telegram needs the internet. The node is saved without
a webhook trigger or a bot token (both optional); its registration then fails and is only
logged. A test run starts the flow at the node with the payload as `telegram_payload`, as a
real update would, and the node copies each selected field into its variable.
Created as the superadmin: saving trigger nodes and test runs need `flows:use` and `flows:update`.
"""

import uuid

import pytest

from fixtures.ui import NODE_SPACING
from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_flow
from helpers.polling import session_diagnostics, wait_for_session_status

TELEGRAM_NODE_NAME = "e2e_telegram"
TEST_RUN_NODE_TYPE = "telegram-trigger"
RUN_TIMEOUT_SECONDS = 120
# Selected fields of a `message` update and the variables they are copied into.
TEXT_VARIABLE = "user_text"
MESSAGE_ID_VARIABLE = "message_id"


def telegram_flow_payload(graph_id: int, save_version: int) -> dict:
    """Telegram trigger node (the entrypoint, no Start node) -> End, laid out left to right."""
    # Bulk save accepts only UUIDs as temporary node ids.
    trigger_temp_id = str(uuid.uuid4())
    end_temp_id = str(uuid.uuid4())
    return {
        "save_version": save_version,
        "telegram_trigger_node_list": [
            {
                "temp_id": trigger_temp_id,
                "graph": graph_id,
                "node_name": TELEGRAM_NODE_NAME,
                "fields": [
                    {"parent": "message", "field_name": "text", "variable_path": f"variables.{TEXT_VARIABLE}"},
                    {
                        "parent": "message",
                        "field_name": "message_id",
                        "variable_path": f"variables.{MESSAGE_ID_VARIABLE}",
                    },
                ],
                "test_payload": {},
                "metadata": {"position": {"x": 0, "y": 0}},
            }
        ],
        "end_node_list": [
            {
                "temp_id": end_temp_id,
                "graph": graph_id,
                "output_map": {
                    TEXT_VARIABLE: f"variables.{TEXT_VARIABLE}",
                    MESSAGE_ID_VARIABLE: f"variables.{MESSAGE_ID_VARIABLE}",
                },
                "metadata": {"position": {"x": NODE_SPACING, "y": 0}},
            }
        ],
        "edge_list": [{"graph": graph_id, "start_temp_id": trigger_temp_id, "end_temp_id": end_temp_id}],
    }


@pytest.fixture(scope="module")
def telegram_flow(superadmin_client: ApiClient) -> CreatedFlow:
    return create_flow(superadmin_client, f"e2e-telegram-flow-{unique_suffix()}", telegram_flow_payload)


def telegram_update(message: dict) -> dict:
    """A Telegram update envelope, as Telegram posts it to a bot's webhook."""
    return {"update_id": 100_000_001, "message": message}


def post_test_run(client: ApiClient, flow: CreatedFlow, payload: dict, expect: int) -> dict:
    [node] = flow.saved["telegram_trigger_node_list"]
    return client.post(
        "/api/run-session/test/",
        json={"graph_id": flow.graph_id, "node_type": TEST_RUN_NODE_TYPE, "node_id": node["id"], "payload": payload},
        expect=expect,
    ).json()


def run_update_and_wait(client: ApiClient, flow: CreatedFlow, update: dict) -> dict:
    """Test-run the flow with `update`; return the finished session."""
    session_id = post_test_run(client, flow, update, expect=201)["session_id"]
    status = wait_for_session_status(client, session_id, RUN_TIMEOUT_SECONDS)
    assert status == "end", session_diagnostics(client, session_id)
    return client.get(f"/api/sessions/{session_id}/").json()


def test_update_fields_reach_the_flow(superadmin_client: ApiClient, telegram_flow: CreatedFlow) -> None:
    text = f"hello from telegram {unique_suffix()}"

    session = run_update_and_wait(
        superadmin_client, telegram_flow, telegram_update({"message_id": 42, "text": text})
    )

    variables = session["status_data"]["variables"]
    assert variables[TEXT_VARIABLE] == text
    assert variables[MESSAGE_ID_VARIABLE] == 42
    test_runs = page_results(
        superadmin_client.get(
            "/api/sessions/", params={"graph_id": telegram_flow.graph_id, "is_test_run": "true"}
        ).json()
    )
    assert session["id"] in {run["id"] for run in test_runs}


def test_field_missing_from_the_update_is_empty(superadmin_client: ApiClient, telegram_flow: CreatedFlow) -> None:
    # A real update need not carry every selected field (a photo has no text); the node then
    # sets the field's variable to null.
    session = run_update_and_wait(superadmin_client, telegram_flow, telegram_update({"message_id": 43}))

    variables = session["status_data"]["variables"]
    assert variables[TEXT_VARIABLE] is None
    assert variables[MESSAGE_ID_VARIABLE] == 43


def test_update_with_a_field_not_selected_is_refused(
    superadmin_client: ApiClient, telegram_flow: CreatedFlow
) -> None:
    sessions_before = page_results(
        superadmin_client.get("/api/sessions/", params={"graph_id": telegram_flow.graph_id}).json()
    )

    refused = post_test_run(
        superadmin_client, telegram_flow, telegram_update({"message_id": 44, "caption": "not selected"}), expect=400
    )

    assert "message.caption" in str(refused), refused

    sessions_after = page_results(
        superadmin_client.get("/api/sessions/", params={"graph_id": telegram_flow.graph_id}).json()
    )
    assert len(sessions_after) == len(sessions_before)
