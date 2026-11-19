"""A source whose index has expired is stale: its plugins stay listed, installs are refused, and the
Superadmins get one email per expiry, only through a real SMTP relay and never with an address in
the log."""

import smtplib

import httpx
import pytest
from django.core import mail
from django.core.mail.backends.base import BaseEmailBackend
from django.utils import timezone
from plugins.market.market_alerts import MarketAlertMailer, MarketStaleAlert
from plugins.models import MarketSource

from tests.plugins_tests.market_helpers import (  # noqa: F401
    MARKET_NAME,
    MARKET_URL,
    market,
    market_key,
    market_server,
    media_store,
    run_sync,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
STORE_URL = "/api/plugin-store/"
FIRST_EXPIRY = "2026-01-02T00:00:00Z"
SECOND_EXPIRY = "2026-02-02T00:00:00Z"


class FailingBackend(BaseEmailBackend):
    """A relay that refuses every message."""

    def send_messages(self, email_messages):
        raise smtplib.SMTPRecipientsRefused({"refused@example.com": (550, b"no such user")})


@pytest.fixture
def member_client(client_as, member_only, acme):
    client = client_as(member_only)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.fixture
def smtp_relay(settings):
    """A configured relay (DJANGO_EMAIL_HOST set), delivering into `mail.outbox`."""
    settings.EMAIL_HOST = "smtp.example"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    return settings


@pytest.fixture
def superadmins(superadmin_user, superadmin, django_user_model):
    """Two active Superadmins with an address, one inactive, one without an address, a member."""
    django_user_model.objects.create_user(email="retired@example.com", password="x" * 16, is_superadmin=True, is_active=False)
    no_address = django_user_model.objects.create_user(email="no-address@example.com", password="x" * 16, is_superadmin=True)
    django_user_model.objects.filter(pk=no_address.pk).update(email="")
    django_user_model.objects.create_user(email="member@example.com", password="x" * 16)
    return {superadmin_user.email, superadmin.email}


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    response = superadmin_client.post(
        SOURCES_URL, {"url": MARKET_URL, "public_key": market_key.public_key.to_text()}, format="json"
    )
    assert response.status_code == 201
    return response.json()["id"]


def _publish_expired_index(market, expires_at):
    """A new, validly signed index that had already expired when it was published."""
    market.republish("index", lambda index: index.update(generated_at="2026-01-01T00:00:00Z", expires_at=expires_at))


def _stored_marker(source_id):
    return MarketSource.objects.values_list("stale_alert_expires_at", flat=True).get(pk=source_id)


def test_a_stale_source_says_so_keeps_its_plugins_listed_and_refuses_installs(
    superadmin_client, member_client, market, source_id, media_store
):
    market.publish("weather", "0.1.0")
    _publish_expired_index(market, FIRST_EXPIRY)

    run_sync(source_id)

    sync = superadmin_client.get(f"{SOURCES_URL}{source_id}/").json()["sync"]
    assert (sync["status"], sync["stale"], sync["index_expires_at"]) == ("ok", True, "2026-01-02T00:00:00Z")
    listed = member_client.get(STORE_URL).json()["results"]
    assert [row["plugin_identifier"] for row in listed] == ["weather"]
    page = member_client.get(f"{STORE_URL}{source_id}/weather/")
    assert page.status_code == 200 and page.json()["source"]["index_expired"] is True
    install = superadmin_client.post(
        "/api/admin/plugin-store/install/",
        {"source_id": source_id, "plugin_identifier": "weather", "version": "0.1.0"},
        format="json",
    )
    assert (install.status_code, install.json()["code"]) == (409, "market_index_expired")


def test_a_current_source_is_not_stale_and_sends_nothing(superadmin_client, market, source_id, smtp_relay, superadmins):
    run_sync(source_id)

    assert superadmin_client.get(f"{SOURCES_URL}{source_id}/").json()["sync"]["stale"] is False
    assert mail.outbox == []


def test_each_active_superadmin_gets_one_plain_text_email_of_their_own(market, source_id, smtp_relay, superadmins):
    _publish_expired_index(market, FIRST_EXPIRY)

    run_sync(source_id)

    assert sorted(message.to[0] for message in mail.outbox) == sorted(superadmins)
    assert all(len(message.to) == 1 and not message.cc and not message.bcc for message in mail.outbox)
    message = mail.outbox[0]
    assert message.subject == f"EpicStaff: the plugin market {MARKET_NAME} has an expired listing"
    assert message.content_subtype == "plain" and not getattr(message, "alternatives", None)
    assert f'The listing of the plugin market "{MARKET_NAME}" has expired.' in message.body
    assert f"Address: {MARKET_URL}" in message.body
    assert "Listing expired: 2026-01-02 00:00 UTC" in message.body
    assert "Last sync error: none" in message.body
    assert "http://epicstaff.localhost/workspace/plugin-market/sources" in message.body
    assert "&quot;" not in message.body and "&amp;" not in message.body


def test_the_email_goes_once_per_expiry_and_again_for_a_new_one(market, source_id, smtp_relay, superadmins):
    _publish_expired_index(market, FIRST_EXPIRY)
    run_sync(source_id)
    sent_first = len(mail.outbox)

    run_sync(source_id)
    sent_again = len(mail.outbox) - sent_first
    _publish_expired_index(market, SECOND_EXPIRY)
    run_sync(source_id)

    assert (sent_first, sent_again, len(mail.outbox)) == (2, 0, 4)


def test_a_failed_sync_of_a_stale_source_still_sends_the_email(market, market_server, source_id, smtp_relay, superadmins):
    _publish_expired_index(market, FIRST_EXPIRY)
    run_sync(source_id)
    mail.outbox.clear()
    MarketSource.objects.filter(pk=source_id).update(stale_alert_expires_at=None)
    market_server.answers["index.json"] = httpx.Response(503)

    run_sync(source_id)

    source = MarketSource.objects.get(pk=source_id)
    assert source.sync_status == "failing"
    assert len(mail.outbox) == 2
    assert "Last sync error: market_unreachable" in mail.outbox[0].body


def test_a_relay_that_refuses_every_message_leaves_the_email_for_the_next_sync(
    market, source_id, smtp_relay, superadmins, log_messages
):
    _publish_expired_index(market, FIRST_EXPIRY)
    smtp_relay.EMAIL_BACKEND = "tests.plugins_tests.test_market_stale_alert.FailingBackend"

    run_sync(source_id)

    assert _stored_marker(source_id) is None
    assert [message for message in log_messages if message.startswith("plugins.market.stale_alert")] == [
        f"plugins.market.stale_alert source={source_id} expires_at=2026-01-02T00:00:00Z recipients=2 sent=false"
    ]
    smtp_relay.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    run_sync(source_id)
    assert len(mail.outbox) == 2
    assert _stored_marker(source_id) is not None


def test_without_a_relay_nothing_is_sent_or_claimed_and_a_warning_says_why(
    market, source_id, settings, superadmins, log_messages
):
    settings.EMAIL_HOST = ""
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    _publish_expired_index(market, FIRST_EXPIRY)

    run_sync(source_id)

    assert mail.outbox == []
    assert _stored_marker(source_id) is None
    assert any("no stale alert was sent: email has no SMTP relay" in message for message in log_messages)


def test_the_log_counts_recipients_and_never_names_one(market, source_id, smtp_relay, superadmins, log_messages):
    _publish_expired_index(market, FIRST_EXPIRY)
    smtp_relay.EMAIL_BACKEND = "tests.plugins_tests.test_market_stale_alert.FailingBackend"
    run_sync(source_id)
    smtp_relay.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

    run_sync(source_id)

    assert [message for message in log_messages if message.startswith("plugins.market.stale_alert")][-1] == (
        f"plugins.market.stale_alert source={source_id} expires_at=2026-01-02T00:00:00Z recipients=2 sent=true"
    )
    everything = "\n".join(log_messages)
    assert not [address for address in superadmins | {"refused@example.com"} if address in everything]


def test_a_second_alert_racing_the_first_sends_nothing(market, source_id, smtp_relay, superadmins):
    _publish_expired_index(market, FIRST_EXPIRY)
    run_sync(source_id)
    MarketSource.objects.filter(pk=source_id).update(stale_alert_expires_at=None)
    mail.outbox.clear()

    class RacingMailer(MarketAlertMailer):
        """After the first alert read the source and before it claims, a second worker's alert
        reads, claims and sends."""

        def is_available(self):
            MarketStaleAlert().send_if_due(source_id)
            return super().is_available()

    MarketStaleAlert(mailer=RacingMailer()).send_if_due(source_id)

    assert len(mail.outbox) == 2


def test_once_the_email_went_out_a_lost_relay_is_not_warned_about_on_every_sync(
    market, source_id, smtp_relay, superadmins, log_messages
):
    _publish_expired_index(market, FIRST_EXPIRY)
    run_sync(source_id)
    smtp_relay.EMAIL_HOST = ""

    run_sync(source_id)

    assert len(mail.outbox) == 2
    assert not any("no stale alert was sent" in message for message in log_messages)


def test_an_index_expiring_exactly_now_is_stale(market, source_id, smtp_relay, superadmins):
    run_sync(source_id)
    now = timezone.now()
    MarketSource.objects.filter(pk=source_id).update(index_expires_at=now)

    MarketStaleAlert(clock=lambda: now).send_if_due(source_id)

    assert len(mail.outbox) == 2
    assert _stored_marker(source_id) == now
