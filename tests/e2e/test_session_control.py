"""How a session ends when it does not simply finish: time out, stop, node error.

All three use a one-node flow, Start -> Python -> End.

Timeout (`time_to_live`). Django copies the flow's `time_to_live` (seconds) into each session.
The manager service sweeps every 15 s (`SESSION_TIMEOUT_SWEEP_INTERVAL_SECONDS` in
src/manager/settings.py) for sessions in `run` / `pending` / `wait_for_user` whose
`status_updated_at + time_to_live` has passed and publishes a timeout; crew then stores the
status `expired` and stops the run. `status_updated_at` moves when the status changes, so the
clock starts when the session goes `pending` -> `run`. With a 5 s lifetime the status is therefore
reached within about 5 + 15 s plus crew's own latency; the budget below is 120 s.

Stop. `POST /api/sessions/<id>/stop/` (flows: USE) answers 204 and publishes a stop to crew,
which stores the status `stop` and aborts the node's wait. A node that was sleeping never
finishes: its session has no `finish` message for it and no `graph_end`.

Error. A Python node that raises ends the session with `error`. The sandbox returns only the
exception's text (`str(error)`, no traceback) as the node's stderr, and that text is the node's
error card (`message_data.error`, code `python_code_failed`): the code's own failure, shown as
written. The session's `status_data` gets no `error` of its own for a failure the node's card
already reports (crew adds the fixed `flow_failed` fact only for a failure outside any node), so
the error text is not repeated in the session's status.

The sleeping node keeps its sandbox slot until its sleep ends, even after the session is over;
the sleep is short enough not to hold up later tests.
"""

import time

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import (
    CreatedFlow,
    create_flow,
    runtime_name_of,
    start_session,
)
from helpers.node_flows import messages_of_type, node_flow_save_payload, python_node
from helpers.polling import (
    fetch_session_messages,
    poll,
    session_diagnostics,
    wait_for_session_status,
)

SLEEP_SECONDS = 45
SHORT_TIME_TO_LIVE_SECONDS = 5
# Sweep interval (15 s) + time to live + crew latency, with room for a slow machine.
EXPIRY_TIMEOUT_SECONDS = 120
STATUS_TIMEOUT_SECONDS = 60
# Django writes buffered messages to the database every ~3 s.
MESSAGES_TIMEOUT_SECONDS = 30
SLEEP_CODE = "import time\n\n\ndef main(seconds):\n    time.sleep(seconds)\n    return {'slept': seconds}\n"
RAISING_MESSAGE = "e2e deliberate failure"
RAISING_CODE = f"def main():\n    raise ValueError({RAISING_MESSAGE!r})\n"
NODE_NAME = "e2e_control"


def create_control_flow(
    client: ApiClient, code: str, input_map: dict[str, str], time_to_live: int | None = None
) -> CreatedFlow:
    build = node_flow_save_payload("python_node_list", python_node(NODE_NAME, code, input_map))
    name = f"e2e-session-control-{unique_suffix()}"
    if time_to_live is None:
        return create_flow(client, name, build)
    return create_flow(client, name, build, time_to_live=time_to_live)


def wait_for_node_messages(
    client: ApiClient, flow: CreatedFlow, session_id: int, message_types: tuple[str, ...]
) -> list[dict]:
    """The session's messages once the Python node has stored a message of each type."""
    node_name = runtime_name_of(flow, "python_node_list")
    return poll(
        lambda: fetch_session_messages(client, session_id),
        lambda messages: all(messages_of_type(messages, kind, node_name) for kind in message_types),
        timeout=MESSAGES_TIMEOUT_SECONDS,
        interval=0.5,
        describe=f"{message_types} messages of the node in session {session_id}",
        diagnostics=lambda: session_diagnostics(client, session_id),
    )


def assert_node_never_finished(flow: CreatedFlow, messages: list[dict]) -> None:
    node_name = runtime_name_of(flow, "python_node_list")
    assert messages_of_type(messages, "finish", node_name) == []
    assert messages_of_type(messages, "graph_end") == []


# --- 5.15 session timeout ----------------------------------------------------------------


def test_session_past_its_time_to_live_expires(user_client: ApiClient, timings) -> None:
    flow = create_control_flow(
        user_client, SLEEP_CODE, {"seconds": "variables.seconds"}, SHORT_TIME_TO_LIVE_SECONDS
    )

    started = time.monotonic()
    session_id = start_session(user_client, flow.graph_id, {"seconds": SLEEP_SECONDS})["session_id"]
    status = wait_for_session_status(user_client, session_id, EXPIRY_TIMEOUT_SECONDS)
    expiry_seconds = time.monotonic() - started
    timings.record("session_expiry_seconds", expiry_seconds)

    assert status == "expired", session_diagnostics(user_client, session_id)
    # Not before the lifetime, and well before the node's sleep would have ended.
    assert SHORT_TIME_TO_LIVE_SECONDS <= expiry_seconds < SLEEP_SECONDS
    session = user_client.get(f"/api/sessions/{session_id}/").json()
    assert session["time_to_live"] == SHORT_TIME_TO_LIVE_SECONDS
    assert session["finished_at"] is not None
    assert_node_never_finished(flow, fetch_session_messages(user_client, session_id))


# --- 5.16 stopping a running session -----------------------------------------------------


@pytest.fixture(scope="module")
def sleeping_flow(user_client: ApiClient) -> CreatedFlow:
    return create_control_flow(user_client, SLEEP_CODE, {"seconds": "variables.seconds"})


def test_stopping_a_running_session_ends_it_as_stopped(
    user_client: ApiClient, sleeping_flow: CreatedFlow
) -> None:
    session_id = start_session(user_client, sleeping_flow.graph_id, {"seconds": SLEEP_SECONDS})[
        "session_id"
    ]
    # The node has started once its `start` message is stored: it is sleeping in the sandbox.
    wait_for_node_messages(user_client, sleeping_flow, session_id, ("start",))

    stopped = user_client.post(f"/api/sessions/{session_id}/stop/", expect=204)
    assert stopped.content == b""
    status = wait_for_session_status(user_client, session_id, STATUS_TIMEOUT_SECONDS)
    assert status == "stop", session_diagnostics(user_client, session_id)

    session = user_client.get(f"/api/sessions/{session_id}/").json()
    assert session["finished_at"] is not None
    assert_node_never_finished(sleeping_flow, fetch_session_messages(user_client, session_id))

    # Stopping a session that is already over changes nothing.
    user_client.post(f"/api/sessions/{session_id}/stop/", expect=204)
    assert user_client.get(f"/api/sessions/{session_id}/get-updates/").json()["status"] == "stop"


def test_stopping_an_unknown_session_is_not_found(user_client: ApiClient) -> None:
    user_client.post("/api/sessions/2147483000/stop/", expect=404)


# --- 5.17 error in a node ----------------------------------------------------------------


def test_a_raising_node_ends_the_session_with_a_sanitized_error(user_client: ApiClient) -> None:
    flow = create_control_flow(user_client, RAISING_CODE, {})
    session_id = start_session(user_client, flow.graph_id, {})["session_id"]
    status = wait_for_session_status(user_client, session_id, STATUS_TIMEOUT_SECONDS)
    assert status == "error", session_diagnostics(user_client, session_id)

    # The node's card reports the failure: the session's status adds no error of its own.
    session = user_client.get(f"/api/sessions/{session_id}/").json()
    assert "error" not in session["status_data"], session["status_data"]
    assert RAISING_MESSAGE not in str(session["status_data"])
    assert "Traceback" not in str(session["status_data"])
    assert session["finished_at"] is not None

    # The node's own messages carry what the sandbox returned: the exception's text, no traceback.
    messages = wait_for_node_messages(user_client, flow, session_id, ("python", "error"))
    node_name = runtime_name_of(flow, "python_node_list")
    [python_message] = messages_of_type(messages, "python", node_name)
    execution = python_message["message_data"]["python_code_execution_data"]
    assert execution["returncode"] != 0
    assert RAISING_MESSAGE in execution["stderr"]
    assert "Traceback" not in execution["stderr"]
    [error_message] = messages_of_type(messages, "error", node_name)
    card = error_message["message_data"]["error"]
    assert card["code"] == "python_code_failed", card
    assert RAISING_MESSAGE in card["detail"]
    assert "Traceback" not in card["detail"]
    assert_node_never_finished(flow, messages)
