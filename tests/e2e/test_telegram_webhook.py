"""Telegram trigger through the real ingress: a Telegram-shaped update posted to the webhook service starts a run.

nginx -> webhook service -> Django -> a run, as Telegram's own call would travel, except that the
test posts it from the host. The pieces:

- `WEBHOOK_PUBLIC_BASE_URL` in `e2e.env` is a public-looking https address, so Django accepts a
  Telegram trigger on the direct provider (it judges the address by its text only).
- The trigger has `telegram` auth: the webhook service compares the secret token Telegram sends in
  `X-Telegram-Bot-Api-Secret-Token` with the trigger's secret (letters, digits, `_` and `-`).
- The node's bot token is a fake. Saving the flow tries to register the webhook at
  api.telegram.org, which refuses (or cannot be reached); that is only logged, and the save still
  succeeds. Telegram never calls the stack, so the update is posted here, to the URL Telegram
  would be given: `<live_url>/` (with a trailing slash).

A test run of the same node (no webhook service) is in `test_telegram_trigger.py`.
Created as the superadmin: saving trigger nodes needs `flows:use`.
"""

import functools
import uuid

import pytest

from fixtures.ui import NODE_SPACING
from fixtures.webhooks import create_webhook_trigger, post_to_webhook, wait_until_served, webhook_sessions
from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow
from helpers.polling import poll, session_diagnostics, wait_for_session_status
from helpers.redaction import Secret, register_secret

TELEGRAM_NODE_NAME = "e2e_telegram_hook"
TELEGRAM_KEY_HEADER = "X-Telegram-Bot-Api-Secret-Token"
TEXT_VARIABLE = "user_text"
SESSION_START_TIMEOUT_SECONDS = 60
RUN_TIMEOUT_SECONDS = 180
# Saving the flow registers the webhook at Telegram with retries before giving up.
FLOW_SAVE_TIMEOUT_SECONDS = 120


def telegram_webhook_flow_payload(graph_id: int, save_version: int, trigger_id: int, bot_token_secret_id: int) -> dict:
    """Telegram trigger node bound to the trigger (the entrypoint, no Start node) -> End."""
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
                "webhook_trigger": trigger_id,
                "telegram_bot_api_key_secret_id": bot_token_secret_id,
                "fields": [
                    {"parent": "message", "field_name": "text", "variable_path": f"variables.{TEXT_VARIABLE}"},
                ],
                "test_payload": {},
                "metadata": {"position": {"x": 0, "y": 0}},
            }
        ],
        "end_node_list": [
            {
                "temp_id": end_temp_id,
                "graph": graph_id,
                "output_map": {TEXT_VARIABLE: f"variables.{TEXT_VARIABLE}"},
                "metadata": {"position": {"x": NODE_SPACING, "y": 0}},
            }
        ],
        "edge_list": [{"graph": graph_id, "start_temp_id": trigger_temp_id, "end_temp_id": end_temp_id}],
    }


@pytest.fixture(scope="module")
def telegram_secret_token() -> Secret:
    # At least 32 characters, only letters, digits, `_` and `-` (Telegram's own rule).
    return register_secret(f"e2e-telegram-token-{uuid.uuid4().hex}")


@pytest.fixture(scope="module")
def telegram_webhook_trigger(superadmin_client: ApiClient, telegram_secret_token: Secret) -> dict:
    return create_webhook_trigger(superadmin_client, telegram_secret_token, auth_kind="telegram")


@pytest.fixture(scope="module")
def telegram_webhook_flow(superadmin_client: ApiClient, telegram_webhook_trigger: dict) -> CreatedFlow:
    # The bot token is not a real one: Telegram refuses it, and the refusal is only logged.
    bot_token = superadmin_client.post(
        "/api/secrets/",
        json={
            "name": f"e2e_telegram_bot_token_{unique_suffix()}",
            "value": register_secret(f"123456789:E2E-fake-bot-token-{uuid.uuid4().hex}"),
        },
        expect=201,
    ).json()
    created = superadmin_client.post(
        "/api/graphs/", json={"name": f"e2e-telegram-webhook-flow-{unique_suffix()}", "time_to_live": 600}, expect=201
    ).json()
    build_payload = functools.partial(
        telegram_webhook_flow_payload, trigger_id=telegram_webhook_trigger["id"], bot_token_secret_id=bot_token["id"]
    )
    saved = superadmin_client.post(
        f"/api/graphs/{created['id']}/save/",
        json=build_payload(created["id"], created["save_version"]),
        timeout=FLOW_SAVE_TIMEOUT_SECONDS,
    ).json()
    return CreatedFlow(created, saved)


@pytest.fixture(scope="module")
def served_telegram_webhook(
    anonymous_client: ApiClient, telegram_webhook_trigger: dict, telegram_webhook_flow: CreatedFlow
) -> dict:
    """The trigger once the webhook service serves it (a Telegram trigger needs a node: the flow)."""
    wait_until_served(anonymous_client, telegram_webhook_trigger, key_header=TELEGRAM_KEY_HEADER)
    return telegram_webhook_trigger


def telegram_update(text: str) -> dict:
    """A Telegram update envelope, as Telegram posts it to a bot's webhook."""
    return {
        "update_id": 100_000_002,
        "message": {
            "message_id": 7,
            "date": 1_700_000_000,
            "chat": {"id": 555_000_111, "type": "private"},
            "from": {"id": 555_000_111, "is_bot": False, "first_name": "E2E"},
            "text": text,
        },
    }


def telegram_sessions(client: ApiClient, flow: CreatedFlow) -> list[dict]:
    return webhook_sessions(client, flow, trigger_type="telegram")


def test_flow_with_a_fake_bot_token_is_saved_and_bound_to_the_trigger(
    telegram_webhook_flow: CreatedFlow, telegram_webhook_trigger: dict
) -> None:
    # The failed registration at Telegram did not undo the save.
    [node] = telegram_webhook_flow.saved["telegram_trigger_node_list"]
    assert node["webhook_trigger"] == telegram_webhook_trigger["id"]
    assert node["node_name"] == TELEGRAM_NODE_NAME


def test_update_with_the_secret_token_starts_a_run_with_the_message_field(
    anonymous_client: ApiClient,
    superadmin_client: ApiClient,
    served_telegram_webhook: dict,
    telegram_webhook_flow: CreatedFlow,
    telegram_secret_token: Secret,
) -> None:
    text = f"hello through the webhook service {unique_suffix()}"

    # Telegram's callback URL ends with a slash.
    response = post_to_webhook(
        anonymous_client,
        served_telegram_webhook,
        telegram_secret_token,
        telegram_update(text),
        key_header=TELEGRAM_KEY_HEADER,
        path_suffix="/",
    )

    assert response.status_code == 200, response.text
    assert response.json().get("status") == "success", response.text
    [session] = poll(
        lambda: telegram_sessions(superadmin_client, telegram_webhook_flow),
        lambda sessions: len(sessions) == 1,
        timeout=SESSION_START_TIMEOUT_SECONDS,
        describe=f"the Telegram update to start a run of flow {telegram_webhook_flow.graph_id}",
    )
    status = wait_for_session_status(superadmin_client, session["id"], RUN_TIMEOUT_SECONDS)
    assert status == "end", session_diagnostics(superadmin_client, session["id"])
    detail = superadmin_client.get(f"/api/sessions/{session['id']}/").json()
    assert detail["status_data"]["variables"][TEXT_VARIABLE] == text, session_diagnostics(
        superadmin_client, session["id"]
    )


def test_update_with_a_wrong_or_missing_secret_token_is_refused(
    anonymous_client: ApiClient,
    superadmin_client: ApiClient,
    served_telegram_webhook: dict,
    telegram_webhook_flow: CreatedFlow,
    telegram_secret_token: Secret,
) -> None:
    runs_before = len(telegram_sessions(superadmin_client, telegram_webhook_flow))

    wrong = post_to_webhook(
        anonymous_client,
        served_telegram_webhook,
        f"not-the-token-{uuid.uuid4()}",
        telegram_update("wrong token"),
        key_header=TELEGRAM_KEY_HEADER,
        path_suffix="/",
    )
    missing = post_to_webhook(
        anonymous_client, served_telegram_webhook, None, telegram_update("no token"), path_suffix="/"
    )
    # The webhook trigger's own header is not the one a Telegram trigger reads.
    webhook_header = post_to_webhook(
        anonymous_client,
        served_telegram_webhook,
        telegram_secret_token,
        telegram_update("wrong header"),
        path_suffix="/",
    )

    assert [wrong.status_code, missing.status_code, webhook_header.status_code] == [401, 401, 401]
    assert len(telegram_sessions(superadmin_client, telegram_webhook_flow)) == runs_before


def test_body_that_is_not_a_json_object_is_refused(
    anonymous_client: ApiClient,
    superadmin_client: ApiClient,
    served_telegram_webhook: dict,
    telegram_webhook_flow: CreatedFlow,
    telegram_secret_token: Secret,
) -> None:
    runs_before = len(telegram_sessions(superadmin_client, telegram_webhook_flow))

    # Authenticated first (the body is read only after it), then refused for its shape.
    for body in ([telegram_update("in a list")], "just a string", 42):
        response = post_to_webhook(
            anonymous_client,
            served_telegram_webhook,
            telegram_secret_token,
            body,
            key_header=TELEGRAM_KEY_HEADER,
            path_suffix="/",
        )
        assert response.status_code == 400, (body, response.text)
        assert response.json() == {"detail": "Webhook body must be a JSON object"}
    malformed = anonymous_client.post(
        f"/webhooks/{served_telegram_webhook['public_id']}/{served_telegram_webhook['path']}/",
        content=b"{not json",
        headers={TELEGRAM_KEY_HEADER: telegram_secret_token, "Content-Type": "application/json"},
        expect=None,
    )
    assert malformed.status_code == 400, malformed.text
    assert malformed.json() == {"detail": "Invalid JSON body"}
    assert len(telegram_sessions(superadmin_client, telegram_webhook_flow)) == runs_before
