"""Webhook trigger resources: a secret, a localhost trigger and a flow it starts.

webhook_secret_value -> webhook_trigger -> webhook_flow -> registered_webhook_trigger

The trigger uses the `localhost` provider: no tunnel is opened, and nginx on the e2e stack
forwards `POST /webhooks/<path>` to the webhook service. The webhook service learns the trigger
only after Django pushes its config, so `registered_webhook_trigger` waits for that.
Created as the superadmin: the API tests' role has no webhook permissions, and saving a flow
with a trigger node needs `flows:use`.
"""

import functools
import uuid

import pytest

from fixtures.ui import NODE_SPACING
from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_flow
from helpers.polling import poll
from helpers.redaction import Secret, register_secret

WEBHOOK_NODE_NAME = "e2e_hook"
# The webhook service compares this header with the trigger's secret.
WEBHOOK_KEY_HEADER = "EPICSTAFF_API_KEY"
# Django pushes the trigger config to the webhook service when the flow is saved.
REGISTRATION_TIMEOUT_SECONDS = 60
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


@pytest.fixture(scope="session")
def webhook_secret_value() -> Secret:
    # The API refuses webhook secrets shorter than 32 characters.
    return register_secret(f"e2e-webhook-key-{uuid.uuid4().hex}")


@pytest.fixture(scope="session")
def webhook_trigger(superadmin_client: ApiClient, webhook_secret_value: Secret) -> dict:
    secret = superadmin_client.post(
        "/api/secrets/",
        json={"name": f"e2e_webhook_key_{unique_suffix()}", "value": webhook_secret_value},
        expect=201,
    ).json()
    return superadmin_client.post(
        "/api/webhook-triggers/",
        json={
            "path": f"e2e-hook-{unique_suffix()}",
            "provider_type": "localhost",
            "localhost_config": {"name": "e2e"},
            "auth_kind": "webhook",
            "auth_secret_id": secret["id"],
        },
        expect=201,
    ).json()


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
