"""Webhook trigger refusals beyond a wrong key: an offline trigger and senders outside the allowed list.

Both are decided by the webhook service from the config Django pushes after every change, so a
change is waited for (polling the URL with a wrong key, which never starts a run) before it is
asserted. The session list proves that nothing ran.

- An offline trigger (`is_enabled` false) is not in the webhook service's config set: its URL
  answers 404, as for an unknown path, and the same URL serves again once it is back online.
- A `list` trigger refuses a sender outside `allowed_source_cidrs` with 403 *before* the secret is
  checked (a refused sender learns nothing about the key). The sender is the address nginx
  reports in X-Real-IP, i.e. the e2e host as the stack's network sees it (Docker's gateway on
  Linux, a Docker Desktop VM address elsewhere), which differs per machine. The tests therefore
  use ranges that surely exclude it (documentation addresses) or surely include it (both halves
  of IPv4 and of IPv6).

Not covered: a 409 does not exist (the same route held by two configs is answered 503, and the API
cannot produce it: a path is unique per organization and the URL carries the trigger's own public
id); the 503 "configs not synced" and "temporarily unavailable" need Django, Redis or the webhook
service stopped.
Created as the superadmin: the API tests' role has no webhook permissions.
"""

import uuid

from fixtures.webhooks import (
    create_served_webhook,
    post_to_webhook,
    wait_until_status,
    webhook_sessions,
)
from helpers.api import ApiClient, assert_error, assert_field_error
from helpers.flows import CreatedFlow
from helpers.polling import poll, session_diagnostics, wait_for_session_status
from helpers.redaction import Secret

SESSION_START_TIMEOUT_SECONDS = 60
RUN_TIMEOUT_SECONDS = 180
# Documentation addresses: no sender of the e2e host is ever among them.
EXCLUDING_CIDRS = ["192.0.2.0/24", "2001:db8::/32"]
# Every IPv4 address, in two halves (the API refuses a zero prefix): the e2e host reaches the stack
# over IPv4 (Docker's IPv6 is off by default).
# IPv6 halves are not added: `::/1` is refused, it partly overlaps the IPv4-mapped range.
INCLUDING_CIDRS = ["0.0.0.0/1", "128.0.0.0/1"]


def set_online(client: ApiClient, trigger: dict, is_enabled: bool) -> None:
    client.patch(f"/api/webhook-triggers/{trigger['id']}/", json={"is_enabled": is_enabled}, expect=200)


def set_allowed_senders(client: ApiClient, trigger: dict, cidrs: list[str]) -> None:
    client.patch(
        f"/api/webhook-triggers/{trigger['id']}/",
        json={"source_mode": "list", "allowed_source_cidrs": cidrs},
        expect=200,
    )


def wait_for_one_run(client: ApiClient, flow: CreatedFlow, describe: str) -> dict:
    [session] = poll(
        lambda: webhook_sessions(client, flow),
        lambda sessions: len(sessions) == 1,
        timeout=SESSION_START_TIMEOUT_SECONDS,
        describe=describe,
    )
    return session


def test_offline_trigger_answers_404_and_starts_no_run_until_it_is_back_online(
    superadmin_client: ApiClient, anonymous_client: ApiClient, webhook_secret_value: Secret
) -> None:
    trigger, flow = create_served_webhook(superadmin_client, anonymous_client, webhook_secret_value)

    set_online(superadmin_client, trigger, False)
    wait_until_status(anonymous_client, trigger, lambda status: status == 404, "the offline trigger to answer 404")
    # The right key does not help: the URL does not exist while the trigger is offline.
    assert post_to_webhook(anonymous_client, trigger, webhook_secret_value).status_code == 404
    assert webhook_sessions(superadmin_client, flow) == []

    set_online(superadmin_client, trigger, True)
    wait_until_status(anonymous_client, trigger, lambda status: status == 401, "the trigger to be served again")
    response = post_to_webhook(anonymous_client, trigger, webhook_secret_value)
    assert response.status_code == 200, response.text
    session = wait_for_one_run(
        superadmin_client, flow, f"the webhook to start a run of flow {flow.graph_id} after the trigger is back online"
    )
    status = wait_for_session_status(superadmin_client, session["id"], RUN_TIMEOUT_SECONDS)
    assert status == "end", session_diagnostics(superadmin_client, session["id"])


def test_sender_outside_the_allowed_list_is_refused_before_the_secret_is_checked(
    superadmin_client: ApiClient, anonymous_client: ApiClient, webhook_secret_value: Secret
) -> None:
    trigger, flow = create_served_webhook(
        superadmin_client,
        anonymous_client,
        webhook_secret_value,
        source_mode="list",
        allowed_source_cidrs=EXCLUDING_CIDRS,
    )

    right_key = post_to_webhook(anonymous_client, trigger, webhook_secret_value)
    wrong_key = post_to_webhook(anonymous_client, trigger, f"not-the-key-{uuid.uuid4()}")
    no_key = post_to_webhook(anonymous_client, trigger, None)

    # The same answer whatever the key: the secret is not even looked at.
    assert [right_key.status_code, wrong_key.status_code, no_key.status_code] == [403, 403, 403]
    assert right_key.json() == wrong_key.json()
    assert assert_error(right_key, 403, "forbidden")["detail"] == "Sender not allowed"
    assert webhook_sessions(superadmin_client, flow) == []


def test_sender_inside_the_allowed_list_still_needs_the_secret(
    superadmin_client: ApiClient, anonymous_client: ApiClient, webhook_secret_value: Secret
) -> None:
    trigger, flow = create_served_webhook(
        superadmin_client,
        anonymous_client,
        webhook_secret_value,
        source_mode="list",
        allowed_source_cidrs=INCLUDING_CIDRS,
    )

    # Past the sender check, the wrong key meets the secret check.
    assert post_to_webhook(anonymous_client, trigger, f"not-the-key-{uuid.uuid4()}").status_code == 401
    assert webhook_sessions(superadmin_client, flow) == []

    response = post_to_webhook(anonymous_client, trigger, webhook_secret_value)
    assert response.status_code == 200, response.text
    wait_for_one_run(
        superadmin_client, flow, f"the webhook to start a run of flow {flow.graph_id} for an allowed sender"
    )


def test_changing_the_allowed_senders_takes_effect_on_the_served_url(
    superadmin_client: ApiClient, anonymous_client: ApiClient, webhook_secret_value: Secret
) -> None:
    trigger, flow = create_served_webhook(
        superadmin_client,
        anonymous_client,
        webhook_secret_value,
        source_mode="list",
        allowed_source_cidrs=EXCLUDING_CIDRS,
    )
    assert post_to_webhook(anonymous_client, trigger, webhook_secret_value).status_code == 403

    set_allowed_senders(superadmin_client, trigger, INCLUDING_CIDRS)
    wait_until_status(anonymous_client, trigger, lambda status: status == 401, "the widened list to take effect")
    assert post_to_webhook(anonymous_client, trigger, webhook_secret_value).status_code == 200
    wait_for_one_run(
        superadmin_client, flow, f"the webhook to start a run of flow {flow.graph_id} after the list was widened"
    )

    set_allowed_senders(superadmin_client, trigger, EXCLUDING_CIDRS)
    wait_until_status(anonymous_client, trigger, lambda status: status == 403, "the narrowed list to take effect")
    assert post_to_webhook(anonymous_client, trigger, webhook_secret_value).status_code == 403
    assert len(webhook_sessions(superadmin_client, flow)) == 1


def test_list_mode_refuses_a_range_covering_every_address_and_an_empty_list(superadmin_client: ApiClient) -> None:
    for entries in (["0.0.0.0/0"], []):
        refused = superadmin_client.post(
            "/api/webhook-triggers/",
            json={
                "path": f"e2e-hook-refused-{uuid.uuid4().hex[:8]}",
                "source_mode": "list",
                "allowed_source_cidrs": entries,
            },
            expect=None,
        )
        assert_field_error(refused, 400, "allowed_source_cidrs", "invalid")
