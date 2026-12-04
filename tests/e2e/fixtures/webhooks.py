"""Webhook trigger resources: a secret, a direct trigger and a flow it starts.

webhook_secret_value -> webhook_trigger -> webhook_flow -> registered_webhook_trigger

Tests that change a trigger (offline, allowed senders, Telegram auth) make their own with
`create_served_webhook`, so the shared one stays as the other tests expect it.

The trigger uses the `direct` provider: no tunnel is opened, and nginx on the e2e stack
forwards `POST /webhooks/<public id>/<path>` to the webhook service. The webhook service learns the trigger
only after Django pushes its config, so `registered_webhook_trigger` waits for that.
Created as the superadmin: the API tests' role has no webhook permissions, and saving a flow
with a trigger node needs `flows:use`.
"""

import functools
import uuid
from collections.abc import Callable

import httpx
import pytest

from fixtures.ui import NODE_SPACING
from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_flow
from helpers.polling import poll
from helpers.redaction import Secret, register_secret

WEBHOOK_NODE_NAME = "e2e_hook"
# The webhook service compares this header with the trigger's secret.
WEBHOOK_KEY_HEADER = "EPICSTAFF_API_KEY"
# Django pushes the trigger config to the webhook service when the flow is saved.
REGISTRATION_TIMEOUT_SECONDS = 60
# The webhook service answers these until it has the trigger's config (not yet pushed by Django, or
# not synced at all); every other answer comes from the trigger itself.
NOT_SERVED_STATUSES = (404, 503)
# The node's code returns the payload under this key; it lands in the run's variables.
PAYLOAD_RESULT_KEY = "received"
WEBHOOK_NODE_CODE = (
    f"def main(trigger_payload: dict, **kwargs):\n    return {{{PAYLOAD_RESULT_KEY!r}: trigger_payload}}\n"
)


def webhook_flow_save_payload(graph_id: int, save_version: int, trigger_id: int) -> dict:
    """Webhook trigger node (the entrypoint, no Start node) -> End, laid out left to right."""
    # Bulk save accepts only UUIDs as temporary node ids.
    trigger_temp_id = str(uuid.uuid4())
    end_temp_id = str(uuid.uuid4())
    return {
        "save_version": save_version,
        "webhook_trigger_node_list": [
            {
                "temp_id": trigger_temp_id,
                "graph": graph_id,
                "node_name": WEBHOOK_NODE_NAME,
                "webhook_trigger": trigger_id,
                "python_code": {"code": WEBHOOK_NODE_CODE, "entrypoint": "main", "libraries": []},
                "test_payload": {},
                "metadata": {"position": {"x": 0, "y": 0}},
            }
        ],
        "end_node_list": [
            {
                "temp_id": end_temp_id,
                "graph": graph_id,
                "output_map": {PAYLOAD_RESULT_KEY: f"variables.{PAYLOAD_RESULT_KEY}"},
                "metadata": {"position": {"x": NODE_SPACING, "y": 0}},
            }
        ],
        "edge_list": [{"graph": graph_id, "start_temp_id": trigger_temp_id, "end_temp_id": end_temp_id}],
    }


def webhook_url(trigger: dict) -> str:
    """The trigger's URL path: its public id names it, so two organizations may share a path."""
    return f"/webhooks/{trigger['public_id']}/{trigger['path']}"


def webhook_sessions(client: ApiClient, flow: CreatedFlow, trigger_type: str = "webhook") -> list[dict]:
    """The flow's runs started by a trigger (not test runs)."""
    return page_results(
        client.get(
            "/api/sessions/",
            params={"graph_id": flow.graph_id, "trigger_type": trigger_type, "is_test_run": "false"},
        ).json()
    )


def create_webhook_trigger(client: ApiClient, secret_value: str, **trigger_fields: object) -> dict:
    """A direct trigger authenticated by a new secret holding `secret_value`.

    `trigger_fields` add to or replace the request body (`auth_kind`, `source_mode`, ...).
    """
    secret = client.post(
        "/api/secrets/",
        json={"name": f"e2e_webhook_key_{unique_suffix()}", "value": secret_value},
        expect=201,
    ).json()
    body = {
        "path": f"e2e-hook-{unique_suffix()}",
        "provider_type": "direct",
        "auth_kind": "webhook",
        "auth_secret_id": secret["id"],
        **trigger_fields,
    }
    return client.post("/api/webhook-triggers/", json=body, expect=201).json()


def post_to_webhook(
    client: ApiClient,
    trigger: dict,
    key: str | None,
    payload: object = None,
    key_header: str = WEBHOOK_KEY_HEADER,
    path_suffix: str = "",
) -> httpx.Response:
    """POST a JSON payload to the trigger's URL through nginx; any status is returned."""
    headers = {} if key is None else {key_header: key}
    return client.post(
        webhook_url(trigger) + path_suffix,
        json={"probe": "e2e"} if payload is None else payload,
        headers=headers,
        expect=None,
    )


def wait_until_status(
    client: ApiClient,
    trigger: dict,
    accepted: Callable[[int], bool],
    describe: str,
    key_header: str = WEBHOOK_KEY_HEADER,
) -> int:
    """Poll the trigger's URL with a wrong key (it never starts a run) until `accepted(status)`.

    The webhook service learns a change from Django asynchronously, so a status that is the
    effect of a change is waited for, not read once.
    """
    wrong_key = f"not-the-key-{uuid.uuid4()}"
    return poll(
        lambda: post_to_webhook(client, trigger, wrong_key, key_header=key_header).status_code,
        accepted,
        timeout=REGISTRATION_TIMEOUT_SECONDS,
        interval=0.5,
        describe=f"{describe} (trigger {trigger['path']})",
    )


def wait_until_served(client: ApiClient, trigger: dict, key_header: str = WEBHOOK_KEY_HEADER) -> None:
    """Wait until the webhook service answers for the trigger itself (not 404 or 503)."""
    wait_until_status(
        client,
        trigger,
        lambda status: status not in NOT_SERVED_STATUSES,
        "the webhook service to serve the trigger",
        key_header,
    )


def create_served_webhook(
    client: ApiClient, anonymous_client: ApiClient, secret_value: str, **trigger_fields: object
) -> tuple[dict, CreatedFlow]:
    """A new direct trigger and a flow with a webhook node on it, once the webhook service serves it."""
    trigger = create_webhook_trigger(client, secret_value, **trigger_fields)
    flow = create_flow(
        client,
        f"e2e-webhook-flow-{unique_suffix()}",
        functools.partial(webhook_flow_save_payload, trigger_id=trigger["id"]),
    )
    wait_until_served(anonymous_client, trigger)
    return trigger, flow


@pytest.fixture(scope="session")
def webhook_secret_value() -> Secret:
    # The API refuses webhook secrets shorter than 32 characters.
    return register_secret(f"e2e-webhook-key-{uuid.uuid4().hex}")


@pytest.fixture(scope="session")
def webhook_trigger(superadmin_client: ApiClient, webhook_secret_value: Secret) -> dict:
    return create_webhook_trigger(superadmin_client, webhook_secret_value)


@pytest.fixture(scope="session")
def webhook_flow(superadmin_client: ApiClient, webhook_trigger: dict) -> CreatedFlow:
    build_payload = functools.partial(webhook_flow_save_payload, trigger_id=webhook_trigger["id"])
    return create_flow(superadmin_client, f"e2e-webhook-flow-{unique_suffix()}", build_payload)


@pytest.fixture(scope="session")
def registered_webhook_trigger(superadmin_client: ApiClient, webhook_trigger: dict, webhook_flow: CreatedFlow) -> dict:
    """The trigger once the webhook service knows it (its `live_url` is set)."""
    return poll(
        lambda: superadmin_client.get(f"/api/webhook-triggers/{webhook_trigger['id']}/").json(),
        lambda trigger: trigger.get("live_url"),
        timeout=REGISTRATION_TIMEOUT_SECONDS,
        describe=f"webhook trigger {webhook_trigger['path']} to be registered with the webhook service",
    )
