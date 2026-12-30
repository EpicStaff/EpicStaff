"""PUT /api/secrets/{id}/value/: a secret's value changes in place, so everything bound to it
keeps working and uses the new value from its next run.

Presentation tests through the real endpoint; only Redis and Telegram's HTTP API are replaced.
"""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.conf import settings
from rbac.models.enums import Permission, ResourceType
from src.shared.models import UserAction
from tables.models import Graph, Secret
from tables.models.graph_models import TelegramTriggerNode
from tables.models.webhook_models import (
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from realtime.models import RealtimeChannel, TwilioChannel
from tables.services.redis_service import RedisService
from tables.services.secrets import secret_encryption, secret_resolver, secret_service
from tables.services.secrets.declaration_binder import SecretDeclarationBinder
from tables.services.telegram_trigger_service import (
    TelegramTriggerService,
    build_telegram_callback_url,
)
from user_audit import recorder

from tests.error_envelope import details_by_attr
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

OLD_VALUE = "sk-old-value-0000-QzXw"
NEW_VALUE = "sk-new-value-1111-QzXw"
PUBLIC_BASE_URL = "https://hooks.example.com"


def _value_url(secret) -> str:
    return f"/api/secrets/{secret.pk}/value/"


def _plaintext(secret) -> str:
    secret.refresh_from_db()
    return secret_encryption.decrypt(encryptedtext=secret.value)


def _client_in(client_as, user, org):
    client = client_as(user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def secret(acme):
    return secret_service.create(text=OLD_VALUE, org=acme, name="PAYMENTS_KEY")


@pytest.fixture
def admin_client(client_as, admin_acme, acme):
    return _client_in(client_as, admin_acme, acme)


@pytest.fixture
def redis_client(monkeypatch):
    """The Redis client every RedisService publish goes through; RedisService is a singleton."""
    client = MagicMock()
    monkeypatch.setattr(RedisService(), "_redis_client", client)
    return client


def test_changes_the_value_and_keeps_the_secret(admin_client, secret):
    response = admin_client.put(_value_url(secret), {"value": NEW_VALUE}, format="json")

    assert response.status_code == 200, response.content
    assert (response.json()["id"], response.json()["name"]) == (secret.pk, "PAYMENTS_KEY")
    assert "value" not in response.json()
    assert NEW_VALUE not in response.content.decode()
    assert _plaintext(secret) == NEW_VALUE
    assert Secret.objects.filter(org=secret.org).count() == 1


def test_changing_the_value_of_a_placeholder_secret_clears_its_mark(admin_client, admin_acme, acme):
    # What an import runs for a name the organization lacks.
    SecretDeclarationBinder(org_id=acme.id, user=admin_acme, may_create=True, may_read=True).resolve(["IMPORTED_KEY"])
    placeholder = Secret.objects.get(org=acme, name="IMPORTED_KEY")
    detail_url = f"/api/secrets/{placeholder.pk}/"
    assert admin_client.get(detail_url).json().get("is_placeholder") is True

    response = admin_client.put(_value_url(placeholder), {"value": NEW_VALUE}, format="json")

    assert response.status_code == 200, response.content
    assert response.json()["is_placeholder"] is False
    assert admin_client.get(detail_url).json()["is_placeholder"] is False


def test_bindings_by_id_and_by_name_resolve_the_new_value(admin_client, acme, secret):
    """A run resolves bindings at its start: by FK id, or by name for `epicstaff_secret(NAME)`."""
    admin_client.put(_value_url(secret), {"value": NEW_VALUE}, format="json")

    assert secret_resolver.resolve(secret_id=secret.pk, org_id=acme.id) == NEW_VALUE
    assert secret_resolver.resolve_named(names=["PAYMENTS_KEY"], org_id=acme.id) == {"PAYMENTS_KEY": NEW_VALUE}


ALL_SECRET_RIGHTS = Permission.READ | Permission.UPDATE | Permission.USE


def test_update_without_use_changes_the_value(client_as, custom_role_user, acme, secret):
    caller = custom_role_user(acme, "caller@example.com", {ResourceType.SECRETS: Permission.READ | Permission.UPDATE})

    response = _client_in(client_as, caller, acme).put(_value_url(secret), {"value": NEW_VALUE}, format="json")

    assert response.status_code == 200, response.content
    assert _plaintext(secret) == NEW_VALUE


@pytest.mark.parametrize(
    ("caller_org", "secret_rights", "value", "expected_status"),
    [
        pytest.param("beta", ALL_SECRET_RIGHTS, NEW_VALUE, 404, id="another-org"),
        pytest.param("acme", Permission.READ | Permission.USE, NEW_VALUE, 403, id="without-update"),
        pytest.param("acme", ALL_SECRET_RIGHTS, "x" * 8193, 400, id="over-8192-bytes"),
        pytest.param("acme", ALL_SECRET_RIGHTS, "   ", 400, id="blank"),
    ],
)
def test_refused_changes_keep_the_old_value(
    request, client_as, custom_role_user, secret, caller_org, secret_rights, value, expected_status
):
    org = request.getfixturevalue(caller_org)
    caller = custom_role_user(org, "caller@example.com", {ResourceType.SECRETS: secret_rights})

    response = _client_in(client_as, caller, org).put(_value_url(secret), {"value": value}, format="json")

    assert response.status_code == expected_status, response.content
    assert _plaintext(secret) == OLD_VALUE


@pytest.mark.parametrize(
    ("kind", "new_value", "expected_status"),
    [
        (WebhookTriggerAuthKind.WEBHOOK, "x" * 31, 400),
        (WebhookTriggerAuthKind.WEBHOOK, "x" * 32, 200),
        (WebhookTriggerAuthKind.TELEGRAM, "not a telegram token!" + "x" * 32, 400),
    ],
)
def test_a_value_must_still_fit_the_webhook_triggers_it_authenticates(
    admin_client, acme, kind, new_value, expected_status
):
    secret = secret_service.create(text="y" * 40, org=acme, name="TRIGGER_AUTH")
    trigger = WebhookTrigger.objects.create(path="value-change-trigger", org=acme)
    WebhookTriggerAuth.objects.create(trigger=trigger, kind=kind, secret=secret)

    response = admin_client.put(_value_url(secret), {"value": new_value}, format="json")

    assert response.status_code == expected_status, response.content
    assert _plaintext(secret) == (new_value if expected_status == 200 else "y" * 40)


NEW_TELEGRAM_TOKEN = "NewTelegramSecretToken-" + "b" * 16


@pytest.fixture
def telegram_trigger(acme, redis_client, settings):
    """A Telegram trigger on a public https address, recorded as already registered with its secrets."""
    settings.WEBHOOK_PUBLIC_BASE_URL = PUBLIC_BASE_URL
    auth_secret = secret_service.create(text="OldTelegramSecretToken-" + "a" * 16, org=acme, name="TG_AUTH")
    bot_key = secret_service.create(text="111:old-bot-token", org=acme, name="TG_BOT")
    trigger = WebhookTrigger.objects.create(path="tg-value-change", org=acme)
    auth = WebhookTriggerAuth.objects.create(
        trigger=trigger,
        kind=WebhookTriggerAuthKind.TELEGRAM,
        secret=auth_secret,
        registered_webhook_url=build_telegram_callback_url(PUBLIC_BASE_URL, trigger),
        registered_bot_api_key_secret_id=bot_key.pk,
        registered_secret_id=auth_secret.pk,
    )
    # Creating the node registers it on save; only the value change's registration is under test.
    with patch.object(TelegramTriggerService, "register_telegram_trigger"):
        TelegramTriggerNode.objects.create(
            node_name="tg", graph=Graph.objects.create(name="tg", org=acme),
            telegram_bot_api_key_secret=bot_key, webhook_trigger=trigger,
        )
    return SimpleNamespace(auth_secret=auth_secret, bot_key=bot_key, auth=auth)


@pytest.mark.parametrize("changed", ["trigger_auth", "bot_key"])
def test_telegram_is_told_the_new_value_although_the_registration_looks_current(
    admin_client, mocker, django_capture_on_commit_callbacks, telegram_trigger, changed
):
    telegram_api = mocker.patch(
        "tables.services.telegram_trigger_service.requests.request",
        side_effect=lambda method, url, **kwargs: _telegram_answer(url, {"ok": True, "result": True}),
    )
    new_value = NEW_TELEGRAM_TOKEN if changed == "trigger_auth" else "222:new-bot-token"
    changed_secret = telegram_trigger.auth_secret if changed == "trigger_auth" else telegram_trigger.bot_key

    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.put(_value_url(changed_secret), {"value": new_value}, format="json")

    assert response.status_code == 200, response.content
    sent = [(call.args[1], call.kwargs["params"]["secret_token"]) for call in telegram_api.call_args_list]
    expected_bot, expected_token = (
        ("111:old-bot-token", new_value)
        if changed == "trigger_auth"
        else (new_value, _plaintext(telegram_trigger.auth_secret))
    )
    assert sent == [(f"https://api.telegram.org/bot{expected_bot}/setWebhook", expected_token)]


def test_a_failed_telegram_push_keeps_the_value_and_leaves_the_registration_to_retry(
    admin_client, mocker, django_capture_on_commit_callbacks, telegram_trigger
):
    mocker.patch(
        "tables.services.telegram_trigger_service.requests.request",
        side_effect=lambda method, url, **kwargs: _telegram_answer(url, {"ok": False, "description": "Bad Request"}),
    )

    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.put(
            _value_url(telegram_trigger.auth_secret), {"value": NEW_TELEGRAM_TOKEN}, format="json"
        )

    assert response.status_code == 200, response.content
    assert _plaintext(telegram_trigger.auth_secret) == NEW_TELEGRAM_TOKEN
    telegram_trigger.auth.refresh_from_db()
    assert telegram_trigger.auth.registered_secret_id is None


def _telegram_answer(url, body):
    response = requests.models.Response()
    response.status_code = 200
    response.url = url
    response._content = json.dumps(body).encode()
    return response


def test_the_realtime_service_drops_its_cached_twilio_token(
    admin_client, acme, redis_client, django_capture_on_commit_callbacks
):
    secret = secret_service.create(text="twilio-auth-token", org=acme, name="TWILIO_TOKEN")
    channel = RealtimeChannel.objects.create(name="phone", channel_type=RealtimeChannel.ChannelType.TWILIO, org=acme)
    TwilioChannel.objects.create(channel=channel, account_sid="AC123", auth_token_secret=secret)

    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.put(_value_url(secret), {"value": "new-twilio-auth-token"}, format="json")

    assert response.status_code == 200, response.content
    redis_client.publish.assert_called_once_with(
        settings.REALTIME_CHANNELS_INVALIDATE_CHANNEL, json.dumps({"token": str(channel.token)})
    )


def test_records_one_update_without_the_value_even_when_the_tail_stays(
    admin_client, secret, monkeypatch, settings, django_capture_on_commit_callbacks
):
    settings.USER_AUDIT_TRAIL_ENABLED = True
    sent_events = []
    sender = MagicMock(send=sent_events.extend)
    monkeypatch.setattr(recorder, "get_user_audit_sender", lambda: sender)

    with django_capture_on_commit_callbacks(execute=True):
        # Same last four characters as OLD_VALUE, so the tail does not change.
        response = admin_client.put(_value_url(secret), {"value": NEW_VALUE}, format="json")

    assert response.status_code == 200, response.content
    assert [(event.action, event.target_id, event.target_name) for event in sent_events] == [
        (UserAction.UPDATED, str(secret.pk), "PAYMENTS_KEY")
    ]
    recorded = sent_events[0].model_dump_json()
    assert NEW_VALUE not in recorded
    assert OLD_VALUE not in recorded
    assert "QzXw" not in recorded
