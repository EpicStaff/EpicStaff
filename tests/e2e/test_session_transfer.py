"""Session export through the API; sessions cannot be imported.

`POST /api/sessions/export-jobs/` takes `{"ids": [...], "export_format": "json" | "csv"}` or the
list filters instead of `ids` (both is a 400) and answers 202 with a job; the zip holds
`sessions.json` (the `Session` envelope: one `{"session", "messages"}` entry per session) or
`sessions.csv` (one row per message). Needs flows: export, so the superadmin runs it here.
A session is export-only (`SessionStrategy.create_entity` raises, the export is "never imported"):
there is no session import endpoint, so a round trip into the same or another organization cannot
be tested. What can be: the exported messages match the stored ones, the run's variables are not
exported, and another organization's export of the session is a 404.
"""

import csv
import io
import json

import pytest

from fixtures.sessions import SUCCESS_INPUTS
from helpers.api import ApiClient, assert_error
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_python_flow, run_flow_and_wait, wait_for_graph_end
from helpers.transfer import archive_member, run_export_job

EXPORT_PATH = "/api/sessions/export-jobs/"
RUN_TIMEOUT_SECONDS = 180
CSV_COLUMNS = ["session_id", "flow_id", "flow_name", "session_status", "message_id", "node_name", "message_type"]


@pytest.fixture(scope="module")
def exported_flow(superadmin_client: ApiClient) -> CreatedFlow:
    return create_python_flow(superadmin_client, f"e2e-session-export-{unique_suffix()}")


@pytest.fixture(scope="module")
def exported_session_id(superadmin_client: ApiClient, exported_flow: CreatedFlow) -> int:
    run = run_flow_and_wait(superadmin_client, exported_flow.graph_id, SUCCESS_INPUTS, RUN_TIMEOUT_SECONDS)
    assert run.status == "end", run
    return run.session_id


@pytest.fixture(scope="module")
def stored_messages(superadmin_client: ApiClient, exported_session_id: int) -> list[dict]:
    return wait_for_graph_end(superadmin_client, exported_session_id, RUN_TIMEOUT_SECONDS)


@pytest.fixture(scope="module")
def json_archive(superadmin_client: ApiClient, exported_session_id: int, stored_messages: list[dict]) -> bytes:
    return run_export_job(superadmin_client, EXPORT_PATH, {"ids": [exported_session_id]})


def test_json_export_holds_the_session_and_its_messages(
    superadmin_client: ApiClient,
    exported_flow: CreatedFlow,
    exported_session_id: int,
    stored_messages: list[dict],
    json_archive: bytes,
) -> None:
    envelope = json.loads(archive_member(json_archive, "sessions.json"))

    assert envelope["main_entity"] == "Session"
    [entry] = envelope["Session"]
    session = entry["session"]
    assert session["id"] == exported_session_id
    assert session["status"] == "end"
    assert session["graph"] == exported_flow.graph_id
    assert session["graph_name"] == exported_flow.created["name"]
    assert session["trigger_type"] == "manual"
    # The run's variables and status data are never exported.
    assert "variables" not in session
    assert "status_data" not in session

    expected = [(message["id"], message["name"], message["execution_order"]) for message in stored_messages]
    exported = [(message["id"], message["name"], message["execution_order"]) for message in entry["messages"]]
    assert sorted(exported) == sorted(expected)
    exported_data = {message["id"]: message["message_data"] for message in entry["messages"]}
    assert exported_data == {message["id"]: message["message_data"] for message in stored_messages}


def test_csv_export_has_a_row_per_message(
    superadmin_client: ApiClient,
    exported_flow: CreatedFlow,
    exported_session_id: int,
    stored_messages: list[dict],
) -> None:
    archive = run_export_job(
        superadmin_client, EXPORT_PATH, {"ids": [exported_session_id], "export_format": "csv"}
    )

    rows = list(csv.DictReader(io.StringIO(archive_member(archive, "sessions.csv").decode("utf-8"))))

    assert set(CSV_COLUMNS) <= set(rows[0])
    assert {row["session_id"] for row in rows} == {str(exported_session_id)}
    assert {row["flow_id"] for row in rows} == {str(exported_flow.graph_id)}
    assert {row["session_status"] for row in rows} == {"end"}
    assert sorted(int(row["message_id"]) for row in rows) == sorted(message["id"] for message in stored_messages)


def test_export_by_filters_selects_the_same_session(
    superadmin_client: ApiClient, exported_flow: CreatedFlow, exported_session_id: int, json_archive: bytes
) -> None:
    archive = run_export_job(superadmin_client, EXPORT_PATH, {"graph_id": exported_flow.graph_id})

    by_filter = json.loads(archive_member(archive, "sessions.json"))["Session"]
    by_ids = json.loads(archive_member(json_archive, "sessions.json"))["Session"]
    assert [entry["session"]["id"] for entry in by_filter] == [exported_session_id]
    assert by_filter == by_ids


def test_filters_that_match_nothing_are_not_found(superadmin_client: ApiClient, exported_flow: CreatedFlow) -> None:
    superadmin_client.post(EXPORT_PATH, json={"graph_id": exported_flow.graph_id, "status": ["error"]}, expect=404)
    superadmin_client.post(EXPORT_PATH, json={"graph_id": 2_147_483_000}, expect=404)


def test_ids_and_filters_together_are_refused(
    superadmin_client: ApiClient, exported_flow: CreatedFlow, exported_session_id: int
) -> None:
    superadmin_client.post(
        EXPORT_PATH, json={"ids": [exported_session_id], "graph_id": exported_flow.graph_id}, expect=400
    )


def test_another_organization_cannot_export_the_session(
    other_org_superadmin_client: ApiClient, exported_session_id: int
) -> None:
    response = other_org_superadmin_client.post(EXPORT_PATH, json={"ids": [exported_session_id]}, expect=None)

    assert_error(response, 404, "export_entities_not_found")


def test_exporting_needs_the_export_right(user_client: ApiClient, exported_session_id: int) -> None:
    response = user_client.post(EXPORT_PATH, json={"ids": [exported_session_id]}, expect=None)

    assert_error(response, 403, "permission_denied")
