"""Telegram registration failures must never expose the bot token or the
webhook `secret_token`.

Both travel in the Telegram request URL
(`https://api.telegram.org/bot<token>/setWebhook?url=...&secret_token=...`),
and `requests` copies that URL into the text of its exceptions. These tests
drive real `requests` exceptions and responses (only the outbound HTTP call is
faked) through the service and the webhook-trigger API, and check where the
failure surfaces: the raised error, the API response and the loguru log.
"""

from typing import Callable
from unittest.mock import patch
from urllib.parse import urlencode

import pytest
import requests
from django.test import TestCase
from django.urls import reverse
from loguru import logger
from requests.exceptions import ConnectionError, ReadTimeout

from tables.exceptions import RegisterTelegramTriggerError
from tables.models import Secret
from tables.models.graph_models import Graph, TelegramTriggerNode
from tables.models.webhook_models import (
    WebhookTrigger,
    WebhookTriggerAuthKind,
)
from tables.services import telegram_trigger_service as telegram_trigger_module
from tables.services.secrets import secret_service
from tables.services.secrets.exceptions import SecretResolutionError
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.webhook_trigger_service import WebhookTriggerService

BOT_TOKEN = "123456789:AAHfakeBotTokenForRedactionTests_xyz"
SECRET_TOKEN = "TelegramWebhookSecretForRedactionTests0001"
ROTATED_SECRET_TOKEN = "TelegramWebhookSecretForRedactionTests0002"
SENSITIVE_VALUES = (BOT_TOKEN, SECRET_TOKEN, ROTATED_SECRET_TOKEN)


def _full_url(url: str, params: dict | None) -> str:
    return f"{url}?{urlencode(params or {})}"


def _http_response(url: str, params: dict | None, status_code: int, body: str):
    response = requests.Response()
    response.status_code = status_code
    response.reason = "Telegram Test Reason"
    response.url = _full_url(url, params)
    response._content = body.encode()
    response.request = requests.Request("POST", response.url).prepare()
    return response


def _connection_error(method, url, params=None, timeout=None):
    raise ConnectionError(
        "HTTPSConnectionPool(host='api.telegram.org', port=443): Max retries "
        f"exceeded with url: {_full_url(url, params)}"
    )


def _timeout(method, url, params=None, timeout=None):
    raise ReadTimeout(
        "HTTPSConnectionPool(host='api.telegram.org', port=443): Read timed "
        f"out. (read timeout=10) url: {_full_url(url, params)}"
    )


def _http_401(method, url, params=None, timeout=None):
    return _http_response(
        url,
        params,
        401,
        f'{{"ok": false, "error_code": 401, "description": "Unauthorized {BOT_TOKEN}"}}',
    )


def _http_500(method, url, params=None, timeout=None):
    return _http_response(url, params, 500, f"<html>{_full_url(url, params)}</html>")


def _non_json_body(method, url, params=None, timeout=None):
    return _http_response(url, params, 200, f"<html>{_full_url(url, params)}</html>")


def _ok_false_body(method, url, params=None, timeout=None):
    return _http_response(
        url,
        params,
        200,
        '{"ok": false, "error_code": 400, "description": '
        f'"Bad Request: bad webhook {_full_url(url, params)}"}}',
    )


def _unexpected_error(method, url, params=None, timeout=None):
    raise ValueError(f"cannot handle {_full_url(url, params)}")


FAILURE_SCENARIOS = {
    "connection_error": _connection_error,
    "timeout": _timeout,
    "http_401": _http_401,
    "http_500": _http_500,
    "non_json_body": _non_json_body,
    "ok_false_body": _ok_false_body,
    "unexpected_error": _unexpected_error,
}


def _assert_contains_no_secret(text: str) -> None:
    for sensitive_value in SENSITIVE_VALUES:
        assert sensitive_value not in text


@pytest.fixture
def captured_logs():
    messages: list[str] = []
    sink_id = logger.add(
        messages.append,
        level="DEBUG",
        format="{message}",
        backtrace=True,
        diagnose=True,
    )
    yield messages
    logger.remove(sink_id)


@pytest.fixture
def telegram_environment(monkeypatch, settings):
    """A public https server, no config publish (Redis) and no retry back-off; the
    Telegram HTTP call itself is faked per test through `requests.request`."""
    settings.WEBHOOK_PUBLIC_BASE_URL = "https://staff.example.com"
    monkeypatch.setattr(WebhookTriggerService, "register_webhooks", lambda self: True)
    monkeypatch.setattr(telegram_trigger_module.time, "sleep", lambda seconds: None)


def _fake_telegram(monkeypatch, fake_request: Callable) -> list[str]:
    requested_urls: list[str] = []

    def _recording_request(method, url, params=None, timeout=None):
        requested_urls.append(url)
        return fake_request(method, url, params=params, timeout=timeout)

    monkeypatch.setattr(telegram_trigger_module.requests, "request", _recording_request)
    return requested_urls


def _create_telegram_trigger(org, path: str) -> WebhookTrigger:
    trigger = WebhookTrigger.objects.create(
        path=path, org=org
    )
    WebhookTriggerService().set_trigger_auth_secret(
        trigger,
        secret=secret_service.create(
            text=SECRET_TOKEN, org=org, name=f"{path}-telegram-secret"
        ),
        kind=WebhookTriggerAuthKind.TELEGRAM,
    )
    return trigger


def _create_node(org, trigger: WebhookTrigger) -> TelegramTriggerNode:
    """Create a node and commit it, so its bot is registered (after the commit)."""
    with TestCase.captureOnCommitCallbacks(execute=True):
        return TelegramTriggerNode.objects.create(
            node_name=f"node-{trigger.path}",
            graph=Graph.objects.create(name=f"g-{trigger.path}", org=org),
            webhook_trigger=trigger,
            telegram_bot_api_key_secret=secret_service.create(
                text=BOT_TOKEN, org=org, name=f"{trigger.path}-bot-secret"
            ),
        )


def _corrupt_secret(secret_id: int) -> None:
    # Not a valid Fernet token, so decryption fails. It embeds the bot token so
    # a traceback that prints the stored value (loguru `diagnose`) would show up.
    Secret.objects.filter(pk=secret_id).update(value=f"not-a-fernet-token-{BOT_TOKEN}")


def _create_node_without_registering(org, trigger: WebhookTrigger) -> TelegramTriggerNode:
    with patch.object(
        TelegramTriggerService,
        "register_telegram_trigger",
        lambda self, telegram_trigger_instance=None, **kwargs: None,
    ):
        return _create_node(org, trigger)


@pytest.mark.django_db
class TestServiceRegistrationError:
    @pytest.mark.parametrize("scenario", FAILURE_SCENARIOS)
    def test_registration_error_carries_no_secret(
        self, default_org, telegram_environment, monkeypatch, captured_logs, scenario
    ):
        trigger = _create_telegram_trigger(default_org, f"redact-svc-{scenario}")
        node = _create_node_without_registering(default_org, trigger)
        _fake_telegram(monkeypatch, FAILURE_SCENARIOS[scenario])

        with pytest.raises(RegisterTelegramTriggerError) as exc_info:
            TelegramTriggerService().register_telegram_trigger(
                telegram_trigger_instance=node
            )

        error = exc_info.value
        _assert_contains_no_secret(repr(error))
        _assert_contains_no_secret(str(error.detail))
        # A chained exception would carry the request URL into any traceback.
        assert error.__cause__ is None
        assert error.__context__ is None
        _assert_contains_no_secret("\n".join(captured_logs))

    @pytest.mark.parametrize(
        "fake_request", [_connection_error, _timeout], ids=["connection_error", "timeout"]
    )
    def test_connection_errors_and_timeouts_are_still_retried_three_times(
        self, default_org, telegram_environment, monkeypatch, fake_request
    ):
        trigger = _create_telegram_trigger(
            default_org, f"redact-svc-retry-{fake_request.__name__.strip('_')}"
        )
        node = _create_node_without_registering(default_org, trigger)
        requested_urls = _fake_telegram(monkeypatch, fake_request)

        with pytest.raises(RegisterTelegramTriggerError):
            TelegramTriggerService().register_telegram_trigger(
                telegram_trigger_instance=node
            )

        assert len(requested_urls) == 3

    def test_undecryptable_bot_key_raises_resolution_error_without_secret(
        self, default_org, telegram_environment, monkeypatch, captured_logs
    ):
        trigger = _create_telegram_trigger(default_org, "redact-svc-corrupt-key")
        node = _create_node_without_registering(default_org, trigger)
        _corrupt_secret(node.telegram_bot_api_key_secret_id)
        requested_urls = _fake_telegram(monkeypatch, _connection_error)

        with pytest.raises(SecretResolutionError) as exc_info:
            TelegramTriggerService().register_telegram_trigger(
                telegram_trigger_instance=node
            )

        _assert_contains_no_secret(repr(exc_info.value))
        _assert_contains_no_secret("\n".join(captured_logs))
        assert requested_urls == []


@pytest.mark.django_db
def test_secret_update_warning_carries_no_secret(
    auth_client, default_org, telegram_environment, monkeypatch, captured_logs
):
    trigger = _create_telegram_trigger(default_org, "redact-api")
    node = _create_node_without_registering(default_org, trigger)
    rotated_secret = secret_service.create(
        text=ROTATED_SECRET_TOKEN, org=default_org, name="redact-api-rotated"
    )
    # Telegram's 401 body echoes the bot token.
    _fake_telegram(monkeypatch, _http_401)

    response = auth_client.patch(
        reverse("webhooktrigger-detail", args=[trigger.id]),
        {"auth_secret_id": rotated_secret.id},
        format="json",
    )

    assert response.status_code == 200, response.json()
    assert f"node {node.pk}" in response.json()["telegram_registration_warning"]
    _assert_contains_no_secret(response.content.decode())
    _assert_contains_no_secret("\n".join(captured_logs))
