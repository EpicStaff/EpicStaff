import httpx
import pytest
import redis.exceptions
from app.core.settings import settings
from app.main import create_app
from app.services import tunnel_config_listener as tunnel_config_listener_module
from app.services.tunnel_registry import ConfigsFailedToRegisterError
from foundation.cryptographer import FernetRotatedCryptographer
from loguru import logger
from src.shared.models import (
    DirectConfigData,
    NgrokConfigData,
    WebhookConfigData,
    WebhookTriggerAuthData,
)
from transport_secrets import TRANSPORT_HKDF_INFO, seal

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


async def _register(
    registry,
    path: str,
    auth=None,
    org_id: int = 1,
    public_id: str = TRIGGER_ID,
    legacy_path_route: bool = False,
) -> DirectConfigData:
    config = DirectConfigData(
        name=path,
        org_id=org_id,
        public_id=public_id,
        legacy_path_route=legacy_path_route,
        auth=auth,
    )
    await registry.register(config)
    return config


@pytest.mark.parametrize("kind", ["webhook", "telegram"])
async def test_authenticated_webhook_is_forwarded_to_django(
    client, tunnel_registry, received_events, kind
):
    config = await _register(tunnel_registry, "telegram-bot", auth=_auth(kind, "secret"))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/telegram-bot/",
        json={"update_id": 1},
        headers={HEADER_BY_KIND[kind]: "secret"},
    )

    assert response.status_code == 200
    assert response.json()["config_id"] == config.unique_id
    # The event names the trigger path, which Django matches against `config_id`.
    assert await received_events() == [
        {"path": "telegram-bot", "payload": {"update_id": 1}, "config_id": config.unique_id}
    ]


@pytest.fixture
def previous_key_sealer(monkeypatch):
    """List a previous transport key in the settings; requested before `client`, so the
    app is built with it. Returns a sealer for that key."""
    monkeypatch.setattr(settings, "SECRETS_TRANSPORT_PREVIOUS_KEYS", [PREVIOUS_TRANSPORT_KEY])
    return FernetRotatedCryptographer(PREVIOUS_TRANSPORT_KEY, hkdf_info=TRANSPORT_HKDF_INFO)


async def test_secret_sealed_under_a_previous_key_still_authenticates(
    previous_key_sealer, client, tunnel_registry, received_events
):
    auth = WebhookTriggerAuthData(
        kind="webhook",
        header_name="EPICSTAFF_API_KEY",
        secret=previous_key_sealer.encrypt("rotated-out-secret"),
    )
    await _register(tunnel_registry, "authed-hook", auth=auth)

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
    client, tunnel_registry, received_events, secret, headers
):
    auth = None if secret is None else _auth("webhook", secret)
    await _register(tunnel_registry, "authed-hook", auth=auth)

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
    client, tunnel_registry, received_events, stored_secret
):
    """Even a token equal to the stored value is refused: only a sealed secret counts,
    and neither the value nor the token is logged."""
    auth = WebhookTriggerAuthData(
        kind="webhook", header_name="EPICSTAFF_API_KEY", secret=stored_secret
    )
    config = await _register(tunnel_registry, "authed-hook", auth=auth)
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
    assert any(config.unique_id in line and "could not be decrypted" in line for line in logged)
    assert all(stored_secret not in line for line in logged)


async def test_presenting_the_sealed_secret_itself_is_rejected(
    client, tunnel_registry, received_events
):
    auth = _auth("webhook", "correct-secret")
    await _register(tunnel_registry, "authed-hook", auth=auth)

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


async def test_two_triggers_sharing_a_path_each_answer_only_on_their_own_url(
    client, tunnel_registry, received_events
):
    acme = await _register(tunnel_registry, "orders", auth=_auth("webhook", "acme-secret"))
    beta = await _register(
        tunnel_registry,
        "orders",
        auth=_auth("webhook", "beta-secret"),
        org_id=2,
        public_id=OTHER_TRIGGER_ID,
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
    assert acme_response.json()["config_id"] == acme.unique_id
    assert beta_response.status_code == 200
    assert beta_response.json()["config_id"] == beta.unique_id
    assert await received_events() == [
        {"path": "orders", "payload": {"a": 1}, "config_id": acme.unique_id},
        {"path": "orders", "payload": {"a": 2}, "config_id": beta.unique_id},
    ]


async def test_one_segment_url_reaches_only_the_legacy_webhook_of_that_path(
    client, tunnel_registry, received_events
):
    """Old URLs name no trigger id; only the trigger that kept its old URL answers."""
    await _register(tunnel_registry, "orders", auth=_auth("webhook", "acme-secret"))
    legacy = await _register(
        tunnel_registry,
        "orders",
        auth=_auth("webhook", "beta-secret"),
        org_id=2,
        public_id=OTHER_TRIGGER_ID,
        legacy_path_route=True,
    )

    response = await client.post(
        "/webhooks/orders/", json={"a": 1}, headers={"EPICSTAFF_API_KEY": "beta-secret"}
    )

    assert response.status_code == 200
    assert response.json()["config_id"] == legacy.unique_id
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
    client, tunnel_registry, received_events, url
):
    await _register(tunnel_registry, "orders", auth=_auth("webhook", "secret"))
    await _register(
        tunnel_registry,
        "invoices",
        auth=_auth("webhook", "secret"),
        org_id=2,
        public_id=OTHER_TRIGGER_ID,
    )

    response = await client.post(url, json={"a": 1}, headers={"EPICSTAFF_API_KEY": "secret"})

    assert response.status_code == 404
    assert await received_events() == []


async def test_trigger_id_in_uppercase_reaches_the_trigger(
    client, tunnel_registry, received_events
):
    config = await _register(tunnel_registry, "orders", auth=_auth("webhook", "secret"))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID.upper()}/orders",
        json={"a": 1},
        headers={"EPICSTAFF_API_KEY": "secret"},
    )

    assert response.status_code == 200
    assert response.json()["config_id"] == config.unique_id


async def test_old_url_answers_404_once_a_config_set_clears_its_legacy_route(
    client, tunnel_registry, received_events
):
    """Stopping the old URL changes only the routes: the new URL keeps working."""
    legacy = DirectConfigData(
        name="orders",
        org_id=1,
        public_id=TRIGGER_ID,
        legacy_path_route=True,
        auth=_auth("webhook", "secret"),
    )
    await tunnel_registry.register_many(WebhookConfigData(direct_configs=[legacy]))
    await tunnel_registry.register_many(
        WebhookConfigData(direct_configs=[legacy.model_copy(update={"legacy_path_route": False})])
    )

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
    client, tunnel_registry, received_events, monkeypatch, empty_json_paths, url
):
    monkeypatch.setattr(settings, "WEBHOOK_EMPTY_JSON_PATHS", empty_json_paths)
    await _register(
        tunnel_registry, "orders", auth=_auth("webhook", "secret"), legacy_path_route=True
    )

    response = await client.post(url, json={"a": 1}, headers={"EPICSTAFF_API_KEY": "secret"})

    assert response.status_code == 200
    assert response.json() == {}
    assert len(await received_events()) == 1


async def test_listing_the_url_path_with_the_trigger_id_is_not_an_empty_json_path(
    client, tunnel_registry, received_events, monkeypatch
):
    monkeypatch.setattr(settings, "WEBHOOK_EMPTY_JSON_PATHS", f"{TRIGGER_ID}/orders")
    config = await _register(tunnel_registry, "orders", auth=_auth("webhook", "secret"))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/orders", json={"a": 1}, headers={"EPICSTAFF_API_KEY": "secret"}
    )

    assert response.json() == {
        "status": "success",
        "message": "Webhook received",
        "config_id": config.unique_id,
    }


@pytest.mark.parametrize(
    "url", [f"/webhooks/{TRIGGER_ID}/orders", "/webhooks/orders/"], ids=["trigger-id", "legacy"]
)
async def test_a_route_two_configs_answer_on_is_refused_with_a_retry(
    client, tunnel_registry, received_events, ngrok_environment, url
):
    """A config set Django read while a trigger switched provider can hold the trigger as
    both its old ngrok and its new direct config, which answer on the same routes; routing
    to either could check the request against the superseded one."""
    auth = _auth("webhook", "secret")
    trigger_as_ngrok = NgrokConfigData(
        name="orders",
        org_id=1,
        public_id=TRIGGER_ID,
        legacy_path_route=True,
        auth_token=seal("ngrok-token"),
        auth=auth,
    )
    trigger_as_direct = DirectConfigData(
        name="orders", org_id=1, public_id=TRIGGER_ID, legacy_path_route=True, auth=auth
    )
    await tunnel_registry.register_many(
        WebhookConfigData(ngrok_configs=[trigger_as_ngrok], direct_configs=[trigger_as_direct])
    )

    response = await client.post(url, json={"a": 1}, headers={"EPICSTAFF_API_KEY": "secret"})

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"
    assert await received_events() == []


@pytest.mark.parametrize("url", ["/webhooks/bot-updates/", "/webhooks/bot-updates"])
async def test_a_bot_registered_before_the_upgrade_reaches_its_legacy_trigger(
    client, tunnel_registry, received_events, url
):
    """Telegram bots registered before URLs carried the trigger id call the old URL with
    the trailing slash setWebhook was given."""
    config = await _register(
        tunnel_registry,
        "bot-updates",
        auth=_auth("telegram", "bot-secret"),
        legacy_path_route=True,
    )

    response = await client.post(
        url,
        json={"update_id": 7},
        headers={"X-Telegram-Bot-Api-Secret-Token": "bot-secret"},
    )

    assert response.status_code == 200
    assert response.json()["config_id"] == config.unique_id
    assert await received_events() == [
        {"path": "bot-updates", "payload": {"update_id": 7}, "config_id": config.unique_id}
    ]


@pytest.mark.parametrize("requested", ["my-hook", "my-hook/"])
async def test_path_matching_ignores_surrounding_slashes(
    client, tunnel_registry, received_events, requested
):
    await _register(tunnel_registry, "/my-hook/", auth=_auth("webhook", "secret"))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/{requested}",
        json={"a": 1},
        headers={"EPICSTAFF_API_KEY": "secret"},
    )

    assert response.status_code == 200
    assert len(await received_events()) == 1


async def test_returns_503_when_no_received_events_receives_the_event(client, tunnel_registry):
    """Telegram only redelivers an update after a non-2xx response, so a 200 for an
    event that reached no listener would lose the chat message."""
    await _register(tunnel_registry, "telegram-bot", auth=_auth("telegram", "tg-secret"))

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
    client, tunnel_registry, received_events, request_options, expected_error
):
    # The body is read only after the path resolves and the caller is authenticated.
    await _register(tunnel_registry, "any-hook", auth=_auth("webhook", "secret"))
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
    client, tunnel_registry, redis_service, monkeypatch, redis_error
):
    """Redis down or past its socket timeout: the event was not handed over, so the
    sender must be asked to retry, not handed a 500."""
    await _register(tunnel_registry, "telegram-bot", auth=_auth("telegram", "tg-secret"))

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


async def test_webhook_registered_by_the_first_config_sync_is_forwarded(
    unsynced_client, tunnel_registry, received_events
):
    auth = _auth("webhook", "secret")
    await tunnel_registry.register_many(
        WebhookConfigData(
            direct_configs=[DirectConfigData(name="hook", org_id=1, public_id=TRIGGER_ID, auth=auth)]
        )
    )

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
    monkeypatch.setattr(tunnel_config_listener_module, "UNHEALTHY_AFTER_UNSYNCED_SECONDS", 0)

    response = await client.get("/")

    assert response.status_code == 503


async def test_webhook_whose_restart_failed_answers_503_and_rejects_its_old_secret(
    client, tunnel_registry, received_events, ngrok_environment
):
    """The old tunnel is gone, so its old secret no longer gets an event through; the
    sender is asked to retry because the webhook still exists in Django."""
    hook = NgrokConfigData(
        name="hook",
        org_id=1,
        public_id=TRIGGER_ID,
        auth_token=seal("old-token"),
        auth=_auth("webhook", "old-secret"),
    )
    await tunnel_registry.register_many(WebhookConfigData(ngrok_configs=[hook]))
    unusable_hook = hook.model_copy(
        update={"auth_token": "gAAAAAforged-ngrok-token", "auth": _auth("webhook", "new-secret")}
    )
    with pytest.raises(ConfigsFailedToRegisterError):
        await tunnel_registry.register_many(WebhookConfigData(ngrok_configs=[unusable_hook]))

    response = await client.post(
        f"/webhooks/{TRIGGER_ID}/hook", json={"a": 1}, headers={"EPICSTAFF_API_KEY": "old-secret"}
    )

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"
    assert await received_events() == []
