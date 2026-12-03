"""Webhook trigger through the real ingress: nginx -> webhook service -> Django -> a run.

A 200 from the webhook service only means the event was published; the session list is the
proof that a run started. Wrong keys and unknown paths are refused before anything runs.
"""

import uuid

from fixtures.webhooks import PAYLOAD_RESULT_KEY, WEBHOOK_KEY_HEADER
from helpers.api import ApiClient, page_results
from helpers.flows import CreatedFlow
from helpers.polling import poll, session_diagnostics, wait_for_session_status
from helpers.redaction import Secret

SESSION_START_TIMEOUT_SECONDS = 60
RUN_TIMEOUT_SECONDS = 180


def webhook_url(trigger: dict) -> str:
    """The trigger's URL path: its public id names it, so two organizations may share a path."""
    return f"/webhooks/{trigger['public_id']}/{trigger['path']}"


def webhook_sessions(client: ApiClient, flow: CreatedFlow) -> list[dict]:
    return page_results(
        client.get(
            "/api/sessions/", params={"graph_id": flow.graph_id, "trigger_type": "webhook", "is_test_run": "false"}
        ).json()
    )


def test_trigger_is_registered_with_the_webhook_service(registered_webhook_trigger: dict) -> None:
    assert registered_webhook_trigger["live_url"].endswith(webhook_url(registered_webhook_trigger))


def test_wrong_key_is_refused(anonymous_client: ApiClient, registered_webhook_trigger: dict) -> None:
    anonymous_client.post(
        webhook_url(registered_webhook_trigger),
        json={"probe": "wrong-key"},
        headers={WEBHOOK_KEY_HEADER: f"not-the-key-{uuid.uuid4()}"},
        expect=401,
    )


def test_missing_key_is_refused(anonymous_client: ApiClient, registered_webhook_trigger: dict) -> None:
    anonymous_client.post(webhook_url(registered_webhook_trigger), json={"probe": "no-key"}, expect=401)


def test_unknown_path_is_not_found(anonymous_client: ApiClient, webhook_secret_value: Secret) -> None:
    anonymous_client.post(
        f"/webhooks/{uuid.uuid4().hex}/e2e-no-such-hook",
        json={"probe": "unknown"},
        headers={WEBHOOK_KEY_HEADER: webhook_secret_value},
        expect=404,
    )


def test_webhook_starts_a_run_that_receives_the_payload(
    anonymous_client: ApiClient,
    superadmin_client: ApiClient,
    registered_webhook_trigger: dict,
    webhook_flow: CreatedFlow,
    webhook_secret_value: Secret,
) -> None:
    payload = {"order": str(uuid.uuid4()), "items": [1, 2, 3]}
    response = anonymous_client.post(
        webhook_url(registered_webhook_trigger),
        json=payload,
        headers={WEBHOOK_KEY_HEADER: webhook_secret_value},
        expect=200,
    ).json()
    assert response.get("status") == "success", response

    [session] = poll(
        lambda: webhook_sessions(superadmin_client, webhook_flow),
        lambda sessions: len(sessions) == 1,
        timeout=SESSION_START_TIMEOUT_SECONDS,
        describe=f"the webhook to start a run of flow {webhook_flow.graph_id}",
    )
    status = wait_for_session_status(superadmin_client, session["id"], RUN_TIMEOUT_SECONDS)
    assert status == "end", session_diagnostics(superadmin_client, session["id"])
    final_variables = superadmin_client.get(f"/api/sessions/{session['id']}/").json()["status_data"]["variables"]
    assert final_variables[PAYLOAD_RESULT_KEY] == payload, session_diagnostics(superadmin_client, session["id"])
