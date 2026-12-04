"""Session audit trail: a finished run's events are searchable and exportable.

The audit trail is opt-in on the e2e stack (OpenSearch + auditor, `run_e2e.py --with-audit`);
without it these tests are skipped. Django mints an audit token; the auditor is reached through
nginx at `/auditor/` with that token. Crew sends events in batches, so a test polls until the
run's events are searchable.
"""

import pytest

from helpers.api import BASE_URL, ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import FlowRun, create_python_flow, run_flow_and_wait
from helpers.payloads import PYTHON_NODE_NAME
from helpers.polling import poll
from helpers.redaction import register_secret

pytestmark = pytest.mark.audit

RUN_TIMEOUT_SECONDS = 180
# Crew flushes events every 1.5 s; OpenSearch makes them searchable about a second later.
SEARCHABLE_TIMEOUT_SECONDS = 60
EXPORT_TIMEOUT_SECONDS = 60
FLOW_INPUTS = {"a": 2, "b": 3}


@pytest.fixture(scope="module")
def audit_enabled(superadmin_client: ApiClient) -> None:
    features = superadmin_client.get("/api/system-info/").json()["features"]
    if not features.get("session_audit"):
        pytest.skip("the session audit trail is off on this stack: run with `run_e2e.py --with-audit`")


@pytest.fixture(scope="module")
def auditor_client(audit_enabled: None, superadmin_client: ApiClient):
    """The auditor through nginx, with an audit token from Django (the superadmin may read and export)."""
    token = register_secret(superadmin_client.post("/api/audit/token/", expect=200).json()["token"])
    client = ApiClient(BASE_URL, {"Authorization": f"Bearer {token}"}, "audit-token")
    yield client
    client.close()


@pytest.fixture(scope="module")
def audited_run(audit_enabled: None, superadmin_client: ApiClient) -> FlowRun:
    flow = create_python_flow(superadmin_client, f"e2e-audit-{unique_suffix()}")
    run = run_flow_and_wait(superadmin_client, flow.graph_id, FLOW_INPUTS, RUN_TIMEOUT_SECONDS)
    assert run.status == "end", run
    return run


def session_filter(session_id: int) -> dict:
    """One leaf of the auditor's filter tree (a tree node is one condition, or and/or/not)."""
    return {"field": "session_id", "op": "equals", "value": session_id}


def session_ids_in(exported: object) -> list[int]:
    """Every `session_id` in an export, whatever rows or wrappers hold them."""
    if isinstance(exported, dict):
        own = [exported["session_id"]] if "session_id" in exported else []
        return own + [session_id for value in exported.values() for session_id in session_ids_in(value)]
    if isinstance(exported, list):
        return [session_id for item in exported for session_id in session_ids_in(item)]
    return []


def search_session(client: ApiClient, session_id: int) -> list[dict]:
    body = {"filters": session_filter(session_id), "size": 200}
    return client.post("/auditor/api/audit/sessions/search", json=body).json()["items"]


def test_run_is_recorded_in_the_audit_trail(auditor_client: ApiClient, audited_run: FlowRun) -> None:
    items = poll(
        lambda: search_session(auditor_client, audited_run.session_id),
        lambda found: any(item["kind"] == "event" and item.get("status") == "completed" for item in found),
        timeout=SEARCHABLE_TIMEOUT_SECONDS,
        describe=f"session {audited_run.session_id}'s audit events to be searchable",
    )
    assert {item["session_id"] for item in items} == {audited_run.session_id}
    assert any(item["kind"] == "session" for item in items), items
    assert any(PYTHON_NODE_NAME in (item.get("name") or "") for item in items), items


def test_run_events_export_as_json(auditor_client: ApiClient, audited_run: FlowRun) -> None:
    poll(
        lambda: search_session(auditor_client, audited_run.session_id),
        lambda found: bool(found),
        timeout=SEARCHABLE_TIMEOUT_SECONDS,
        describe=f"session {audited_run.session_id}'s audit events to be searchable",
    )
    job_id = auditor_client.post(
        "/auditor/api/audit/sessions/export",
        json={"format": "json", "filters": session_filter(audited_run.session_id)},
        expect=(200, 201, 202),
    ).json()["job_id"]
    export = poll(
        lambda: auditor_client.get(f"/auditor/api/audit/sessions/export/{job_id}", expect=(200, 202)),
        lambda response: response.status_code == 200,
        timeout=EXPORT_TIMEOUT_SECONDS,
        describe=f"audit export {job_id} to finish",
    )
    # The exported file is JSON holding the run's events, and only this run's.
    exported_session_ids = set(session_ids_in(export.json()))
    assert exported_session_ids == {audited_run.session_id}, exported_session_ids


def test_audit_search_is_refused_without_a_token(audit_enabled: None) -> None:
    client = ApiClient.anonymous(BASE_URL)
    try:
        client.post(
            "/auditor/api/audit/sessions/search",
            json={"filters": session_filter(1), "size": 1},
            expect=(401, 403),
        )
    finally:
        client.close()
