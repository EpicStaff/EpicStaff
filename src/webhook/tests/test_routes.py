import re

import httpx
import pytest
import redis.exceptions
from app.core.settings import settings
from app.main import create_app
from app.services import trigger_config_listener as trigger_config_listener_module
from foundation.cryptographer import FernetRotatedCryptographer
from loguru import logger
from src.shared.models import WebhookTriggerAuthData, WebhookTriggerConfigData
from transport_secrets import TRANSPORT_HKDF_INFO, seal
from trigger_sets import serve

PREVIOUS_TRANSPORT_KEY = "webhook-tests-previous-transport-key"
# Public ids as Django sends them: uuid4().hex.
TRIGGER_ID = "3f6c1a9e0b2d4c8e9a7f5b1d2e3c4a6b"
OTHER_TRIGGER_ID = "9d8e7f6a5b4c4d2e8f0a9b8c7d6e5f4a"

AUTHENTICATION_FAILED = {
    "type": "client_error",
    "errors": [
        {
            "code": "unauthorized",
            "detail": "Webhook authentication failed",
            "attr": None,
            "context": None,
        }
    ],
}

HEADER_BY_KIND = {
    "webhook": "EPICSTAFF_API_KEY",
    "telegram": "X-Telegram-Bot-Api-Secret-Token",
}


def _auth(kind: str, secret: str) -> WebhookTriggerAuthData:
    """The auth config as Django sends it: the secret sealed for transport."""
    return WebhookTriggerAuthData(
        kind=kind,
        header_name=HEADER_BY_KIND[kind],
        secret=seal(secret),
    )


def _trigger(
    path: str,
    auth=None,
    org_id: int = 1,
    public_id: str = TRIGGER_ID,
    legacy_path_route: bool = False,
) -> WebhookTriggerConfigData:
    return WebhookTriggerConfigData(
        path=path,
        org_id=org_id,
        public_id=public_id,
        legacy_path_route=legacy_path_route,
        auth=auth,
    )


@pytest.mark.parametrize("kind", ["webhook", "telegram"])
async def test_authenticated_webhook_is_forwarded_to_django(
    client, trigger_registry, received_events, kind
):
    serve(trigger_registry, _trigger("telegram-bot", auth=_auth(kind, "secret")))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/telegram-bot/",
        json={"update_id": 1},
        headers={HEADER_BY_KIND[kind]: "secret"},
    )

    assert response.status_code == 200
    assert response.json()["config_id"] == "1:telegram-bot"
    # The event names the trigger path and the trigger's config id, from which Django reads
    # the organization and the path.
    assert await received_events() == [
        {"path": "telegram-bot", "payload": {"update_id": 1}, "config_id": "1:telegram-bot"}
    ]


@pytest.fixture
def previous_key_sealer(monkeypatch):
    """List a previous transport key in the settings; requested before `client`, so the
    app is built with it. Returns a sealer for that key."""
    monkeypatch.setattr(settings, "SECRETS_TRANSPORT_PREVIOUS_KEYS", [PREVIOUS_TRANSPORT_KEY])
    return FernetRotatedCryptographer(PREVIOUS_TRANSPORT_KEY, hkdf_info=TRANSPORT_HKDF_INFO)


async def test_secret_sealed_under_a_previous_key_still_authenticates(
    previous_key_sealer, client, trigger_registry, received_events
):
    auth = WebhookTriggerAuthData(
        kind="webhook",
        header_name="EPICSTAFF_API_KEY",
        secret=previous_key_sealer.encrypt("rotated-out-secret"),
    )
    serve(trigger_registry, _trigger("authed-hook", auth=auth))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/authed-hook",
        json={"a": 1},
        headers={"EPICSTAFF_API_KEY": "rotated-out-secret"},
    )

    assert response.status_code == 200
    assert len(await received_events()) == 1


@pytest.mark.parametrize(
    ("secret", "headers"),
    [
        ("correct-secret", {}),
        ("correct-secret", {"EPICSTAFF_API_KEY": "wrong-secret"}),
        ("correct-secret", {"EPICSTAFF_API_KEY": ""}),
        # No auth configured must fail closed: there is no unauthenticated dispatch.
        (None, {"EPICSTAFF_API_KEY": "correct-secret"}),
    ],
    ids=["missing-header", "wrong-secret", "empty-header", "path-without-auth"],
)
async def test_unauthenticated_webhook_is_rejected_with_401(
    client, trigger_registry, received_events, secret, headers
):
    auth = None if secret is None else _auth("webhook", secret)
    serve(trigger_registry, _trigger("authed-hook", auth=auth))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/authed-hook", json={"a": 1}, headers=headers
    )

    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_FAILED
    assert await received_events() == []


@pytest.mark.parametrize(
    "stored_secret", ["raw-secret", "gAAAAAforged-secret"], ids=["plaintext", "forged"]
)
async def test_secret_that_cannot_be_decrypted_rejects_like_failed_auth(
    client, trigger_registry, received_events, stored_secret
):
    """Even a token equal to the stored value is refused: only a sealed secret counts,
    and neither the value nor the token is logged."""
    auth = WebhookTriggerAuthData(
        kind="webhook", header_name="EPICSTAFF_API_KEY", secret=stored_secret
    )
    config = _trigger("authed-hook", auth=auth)
    serve(trigger_registry, config)
    logged: list[str] = []
    sink_id = logger.add(logged.append, format="{message}")
    try:
        response = await client.post(
            f"/webhooks/{TRIGGER_ID}/authed-hook",
            json={"a": 1},
            headers={"EPICSTAFF_API_KEY": stored_secret},
        )
    finally:
        logger.remove(sink_id)

    assert response.status_code == 401
    assert response.json() == AUTHENTICATION_FAILED
    assert await received_events() == []
    assert any(config.config_id in line and "could not be decrypted" in line for line in logged)
    assert all(stored_secret not in line for line in logged)


async def test_presenting_the_sealed_secret_itself_is_rejected(
    client, trigger_registry, received_events
):
    auth = _auth("webhook", "correct-secret")
    serve(trigger_registry, _trigger("authed-hook", auth=auth))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/authed-hook",
        json={"a": 1},
        headers={"EPICSTAFF_API_KEY": auth.secret},
    )

    assert response.status_code == 401
    assert await received_events() == []


async def test_unregistered_path_returns_404(client, received_events):
    response = await client.post("/webhooks/never-registered", json={"a": 1})

    assert response.status_code == 404
    assert response.json() == {
        "type": "client_error",
        "errors": [
            {
                "code": "not_found",
                "detail": "No webhook registered for path 'never-registered'",
                "attr": None,
                "context": None,
            }
        ],
    }
    assert await received_events() == []


async def test_a_404_names_neither_the_served_triggers_nor_their_organizations(
    client, trigger_registry
):
    """Every organization's triggers share this service: a request for an unknown path must
    not reveal, in the answer or the log, which triggers the others have."""
    serve(
        trigger_registry,
        _trigger("orders", auth=_auth("webhook", "secret"), org_id=7),
        _trigger("invoices", auth=_auth("webhook", "secret"), org_id=8, public_id=OTHER_TRIGGER_ID),
    )
    logged: list[str] = []
    sink_id = logger.add(logged.append, format="{message}")
    try:
        response = await client.post("/webhooks/never-registered", json={"a": 1})
    finally:
        logger.remove(sink_id)

    assert response.status_code == 404
    for served in ("7:orders", "8:invoices", TRIGGER_ID, OTHER_TRIGGER_ID):
        assert served not in response.text
        assert all(served not in line for line in logged)


async def test_two_triggers_sharing_a_path_each_answer_only_on_their_own_url(
    client, trigger_registry, received_events
):
    serve(
        trigger_registry,
        _trigger("orders", auth=_auth("webhook", "acme-secret")),
        _trigger(
            "orders",
            auth=_auth("webhook", "beta-secret"),
            org_id=2,
            public_id=OTHER_TRIGGER_ID,
        ),
    )

    acme_response = await client.post(
        f"/webhooks/{TRIGGER_ID}/orders", json={"a": 1}, headers={"EPICSTAFF_API_KEY": "acme-secret"}
    )
    beta_response = await client.post(
        f"/webhooks/{OTHER_TRIGGER_ID}/orders",
        json={"a": 2},
        headers={"EPICSTAFF_API_KEY": "beta-secret"},
    )

    assert acme_response.status_code == 200
    assert acme_response.json()["config_id"] == "1:orders"
    assert beta_response.status_code == 200
    assert beta_response.json()["config_id"] == "2:orders"
    assert await received_events() == [
        {"path": "orders", "payload": {"a": 1}, "config_id": "1:orders"},
        {"path": "orders", "payload": {"a": 2}, "config_id": "2:orders"},
    ]


async def test_one_segment_url_reaches_only_the_legacy_webhook_of_that_path(
    client, trigger_registry, received_events
):
    """Old URLs name no trigger id; only the trigger that kept its old URL answers."""
    serve(
        trigger_registry,
        _trigger("orders", auth=_auth("webhook", "acme-secret")),
        _trigger(
            "orders",
            auth=_auth("webhook", "beta-secret"),
            org_id=2,
            public_id=OTHER_TRIGGER_ID,
            legacy_path_route=True,
        ),
    )

    response = await client.post(
        "/webhooks/orders/", json={"a": 1}, headers={"EPICSTAFF_API_KEY": "beta-secret"}
    )

    assert response.status_code == 200
    assert response.json()["config_id"] == "2:orders"
    assert [event["path"] for event in await received_events()] == ["orders"]


@pytest.mark.parametrize(
    "url",
    [
        # No webhook of that path kept its old URL.
        "/webhooks/orders",
        # No trigger has this id.
        "/webhooks/00000000000000000000000000000000/orders",
        # The right path with the id of the other trigger, whose path is "invoices".
        f"/webhooks/{OTHER_TRIGGER_ID}/orders",
        # The right id with the other trigger's path.
        f"/webhooks/{TRIGGER_ID}/invoices",
        # The id is only accepted as 32 hex characters.
        "/webhooks/3f6c1a9e-0b2d-4c8e-9a7f-5b1d2e3c4a6b/orders",
        f"/webhooks/{TRIGGER_ID[:-1]}/orders",
        f"/webhooks/{TRIGGER_ID}0/orders",
        "/webhooks/zz6c1a9e0b2d4c8e9a7f5b1d2e3c4a6b/orders",
        # A trigger path never contains "/", so no URL has three segments.
        f"/webhooks/{TRIGGER_ID}/orders/extra",
        f"/webhooks/{TRIGGER_ID}//orders",
        "/webhooks/",
    ],
    ids=[
        "one-segment-no-legacy",
        "unknown-id",
        "path-with-another-triggers-id",
        "id-with-another-triggers-path",
        "id-with-dashes",
        "id-too-short",
        "id-too-long",
        "id-not-hex",
        "three-segments",
        "empty-segment",
        "empty",
    ],
)
async def test_url_naming_no_trigger_returns_404(
    client, trigger_registry, received_events, url
):
    serve(
        trigger_registry,
        _trigger("orders", auth=_auth("webhook", "secret")),
        _trigger(
            "invoices",
            auth=_auth("webhook", "secret"),
            org_id=2,
            public_id=OTHER_TRIGGER_ID,
        ),
    )

    response = await client.post(url, json={"a": 1}, headers={"EPICSTAFF_API_KEY": "secret"})

    assert response.status_code == 404
    assert await received_events() == []


async def test_trigger_id_in_uppercase_reaches_the_trigger(
    client, trigger_registry, received_events
):
    serve(trigger_registry, _trigger("orders", auth=_auth("webhook", "secret")))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID.upper()}/orders",
        json={"a": 1},
        headers={"EPICSTAFF_API_KEY": "secret"},
    )

    assert response.status_code == 200
    assert response.json()["config_id"] == "1:orders"


async def test_old_url_answers_404_once_a_config_set_clears_its_legacy_route(
    client, trigger_registry, received_events
):
    """Stopping the old URL changes only the routes: the new URL keeps working."""
    legacy = _trigger("orders", auth=_auth("webhook", "secret"), legacy_path_route=True)
    serve(trigger_registry, legacy)
    serve(trigger_registry, legacy.model_copy(update={"legacy_path_route": False}))

    old_url = await client.post(
        "/webhooks/orders", json={"a": 1}, headers={"EPICSTAFF_API_KEY": "secret"}
    )
    new_url = await client.post(
        f"/webhooks/{TRIGGER_ID}/orders", json={"a": 2}, headers={"EPICSTAFF_API_KEY": "secret"}
    )

    assert old_url.status_code == 404
    assert new_url.status_code == 200
    assert [event["payload"] for event in await received_events()] == [{"a": 2}]


@pytest.mark.parametrize(
    ("empty_json_paths", "url"),
    [
        ("orders", f"/webhooks/{TRIGGER_ID}/orders"),
        ("orders", "/webhooks/orders"),
        (" invoices , /orders/ ", f"/webhooks/{TRIGGER_ID}/orders/"),
    ],
    ids=["trigger-id-url", "legacy-url", "listed-with-spaces-and-slashes"],
)
async def test_empty_json_paths_match_the_trigger_path_on_both_url_forms(
    client, trigger_registry, received_events, monkeypatch, empty_json_paths, url
):
    monkeypatch.setattr(settings, "WEBHOOK_EMPTY_JSON_PATHS", empty_json_paths)
    serve(
        trigger_registry,
        _trigger("orders", auth=_auth("webhook", "secret"), legacy_path_route=True),
    )

    response = await client.post(url, json={"a": 1}, headers={"EPICSTAFF_API_KEY": "secret"})

    assert response.status_code == 200
    assert response.json() == {}
    assert len(await received_events()) == 1


async def test_listing_the_url_path_with_the_trigger_id_is_not_an_empty_json_path(
    client, trigger_registry, received_events, monkeypatch
):
    monkeypatch.setattr(settings, "WEBHOOK_EMPTY_JSON_PATHS", f"{TRIGGER_ID}/orders")
    serve(trigger_registry, _trigger("orders", auth=_auth("webhook", "secret")))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/orders", json={"a": 1}, headers={"EPICSTAFF_API_KEY": "secret"}
    )

    assert response.json() == {
        "status": "success",
        "message": "Webhook received",
        "config_id": "1:orders",
    }


@pytest.mark.parametrize(
    "url", [f"/webhooks/{TRIGGER_ID}/orders", "/webhooks/orders/"], ids=["trigger-id", "legacy"]
)
async def test_a_route_two_configs_answer_on_is_refused_with_a_retry(
    client, trigger_registry, received_events, url
):
    """Django never sends two triggers on one route; should a set hold them anyway, routing
    to either could check the request against the wrong one."""
    auth = _auth("webhook", "secret")
    serve(
        trigger_registry,
        *(
            _trigger("orders", auth=auth, org_id=org_id, legacy_path_route=True)
            for org_id in (1, 2)
        ),
    )

    response = await client.post(url, json={"a": 1}, headers={"EPICSTAFF_API_KEY": "secret"})

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"
    assert await received_events() == []


@pytest.mark.parametrize("url", ["/webhooks/bot-updates/", "/webhooks/bot-updates"])
async def test_a_bot_registered_before_the_upgrade_reaches_its_legacy_trigger(
    client, trigger_registry, received_events, url
):
    """Telegram bots registered before URLs carried the trigger id call the old URL with
    the trailing slash setWebhook was given."""
    serve(
        trigger_registry,
        _trigger(
            "bot-updates",
            auth=_auth("telegram", "bot-secret"),
            legacy_path_route=True,
        ),
    )

    response = await client.post(
        url,
        json={"update_id": 7},
        headers={"X-Telegram-Bot-Api-Secret-Token": "bot-secret"},
    )

    assert response.status_code == 200
    assert response.json()["config_id"] == "1:bot-updates"
    assert await received_events() == [
        {"path": "bot-updates", "payload": {"update_id": 7}, "config_id": "1:bot-updates"}
    ]


@pytest.mark.parametrize("requested", ["my-hook", "my-hook/"])
async def test_path_matching_ignores_surrounding_slashes(
    client, trigger_registry, received_events, requested
):
    serve(trigger_registry, _trigger("/my-hook/", auth=_auth("webhook", "secret")))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/{requested}",
        json={"a": 1},
        headers={"EPICSTAFF_API_KEY": "secret"},
    )

    assert response.status_code == 200
    assert len(await received_events()) == 1


async def test_returns_503_when_no_received_events_receives_the_event(client, trigger_registry):
    """Telegram only redelivers an update after a non-2xx response, so a 200 for an
    event that reached no listener would lose the chat message."""
    serve(trigger_registry, _trigger("telegram-bot", auth=_auth("telegram", "tg-secret")))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/telegram-bot/",
        json={"update_id": 1},
        headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"},
    )

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"
    assert response.json() == {
        "type": "server_error",
        "errors": [
            {
                "code": "service_unavailable",
                "detail": "Webhook receiver is temporarily unavailable",
                "attr": None,
                "context": None,
            }
        ],
    }


@pytest.mark.parametrize(
    ("request_options", "expected_error"),
    [
        (
            {"json": ["not", "an", "object"]},
            {
                "code": "bad_request",
                "detail": "Webhook body must be a JSON object",
                "attr": None,
                "context": None,
            },
        ),
        (
            {"content": b'{"update_id": ', "headers": {"Content-Type": "application/json"}},
            {"code": "bad_request", "detail": "Invalid JSON body", "attr": None, "context": None},
        ),
    ],
    ids=["body-not-an-object", "unparseable-body"],
)
async def test_invalid_body_is_a_400_without_echoing_it(
    client, trigger_registry, received_events, request_options, expected_error
):
    # The body is read only after the path resolves and the caller is authenticated.
    serve(trigger_registry, _trigger("any-hook", auth=_auth("webhook", "secret")))
    options = dict(request_options)
    headers = {**options.pop("headers", {}), HEADER_BY_KIND["webhook"]: "secret"}
    response = await client.post(f"/webhooks/{TRIGGER_ID}/any-hook", headers=headers, **options)

    assert response.status_code == 400
    assert response.json() == {"type": "client_error", "errors": [expected_error]}
    assert "update_id" not in response.text
    assert await received_events() == []


async def test_unknown_route_is_a_404_in_the_error_envelope(client):
    response = await client.get("/no-such-route")

    assert response.status_code == 404
    assert response.json() == {
        "type": "client_error",
        "errors": [{"code": "not_found", "detail": "Not Found", "attr": None, "context": None}],
    }


async def test_an_unhandled_error_is_a_500_that_hides_its_text():
    app = create_app()

    @app.get("/boom")
    async def boom():
        raise RuntimeError("secret internal detail")

    # Starlette re-raises after answering, so the server logs it; the client still gets the answer.
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://webhook") as client:
        response = await client.get("/boom")

    assert response.status_code == 500
    assert response.json() == {
        "type": "server_error",
        "errors": [
            {"code": "unknown", "detail": "Internal server error.", "attr": None, "context": None}
        ],
    }
    assert "secret internal detail" not in response.text


@pytest.mark.parametrize(
    "redis_error", [redis.exceptions.ConnectionError, redis.exceptions.TimeoutError]
)
async def test_returns_503_when_redis_fails_on_publish(
    client, trigger_registry, redis_service, monkeypatch, redis_error
):
    """Redis down or past its socket timeout: the event was not handed over, so the
    sender must be asked to retry, not handed a 500."""
    serve(trigger_registry, _trigger("telegram-bot", auth=_auth("telegram", "tg-secret")))

    async def failing_publish(channel, message):
        raise redis_error("Redis is unreachable")

    monkeypatch.setattr(redis_service.client, "publish", failing_publish)

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/telegram-bot/",
        json={"update_id": 1},
        headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"},
    )

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"
    # The sender is on the internet: the Redis error and channel stay in the server log.
    assert settings.WEBHOOK_MESSAGE_CHANNEL not in response.text
    assert "Redis is unreachable" not in response.text


async def test_webhook_before_the_first_config_sync_returns_503_not_404(
    unsynced_client, received_events
):
    """Before Django's configs arrive every path is unknown; a 404 would tell the sender
    the URL is wrong instead of asking it to retry."""
    response = await unsynced_client.post("/webhooks/hook", json={"a": 1})

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"
    assert await received_events() == []


async def test_webhook_served_by_the_first_config_sync_is_forwarded(
    unsynced_client, trigger_registry, received_events
):
    serve(trigger_registry, _trigger("hook", auth=_auth("webhook", "secret")))

    response = await unsynced_client.post(
        f"/webhooks/{TRIGGER_ID}/hook", json={"a": 1}, headers={"EPICSTAFF_API_KEY": "secret"}
    )

    assert response.status_code == 200
    assert [event["path"] for event in await received_events()] == ["hook"]


async def test_health_check_passes_until_the_config_listener_is_unsynced_too_long(client):
    response = await client.get("/")

    assert response.status_code == 200


async def test_health_check_fails_once_the_config_listener_is_unsynced_too_long(
    client, monkeypatch
):
    # The client's listener never ran, so it has been unsynced since it was created.
    monkeypatch.setattr(trigger_config_listener_module, "UNHEALTHY_AFTER_UNSYNCED_SECONDS", 0)

    response = await client.get("/")

    assert response.status_code == 503


# uvicorn percent-decodes the path before the handler logs it: %0d is a carriage return
# and %1b%5B31m an ANSI colour escape. (A %0a never reaches the handler: the path
# converter does not match a newline.)
FORGED_URL = "/webhooks/forged%0d%1b%5B31mline"
RAW_CONTROL_CHARACTER = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def _assert_forged_path_logged_escaped(logged: list[str]) -> None:
    lines = [line.removesuffix("\n") for line in logged]
    assert any("forged\\r\\x1b[31mline" in line for line in lines)
    assert not any(RAW_CONTROL_CHARACTER.search(line) for line in lines)


# The path is logged before any auth check, so a raw carriage return would let anyone forge
# a log line and an escape sequence would reach the operator's terminal.
async def test_control_characters_in_a_path_logged_while_unsynced_are_escaped(
    logging_as_run_configures_it, unsynced_client
):
    response = await unsynced_client.post(FORGED_URL, json={"a": 1})

    assert response.status_code == 503
    _assert_forged_path_logged_escaped(logging_as_run_configures_it)


async def test_control_characters_in_an_unregistered_path_are_logged_escaped(
    logging_as_run_configures_it, client
):
    response = await client.post(FORGED_URL, json={"a": 1})

    assert response.status_code == 404
    _assert_forged_path_logged_escaped(logging_as_run_configures_it)
