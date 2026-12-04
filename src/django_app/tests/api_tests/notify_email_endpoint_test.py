"""
Tests for POST /api/notify/email/. Uses Django's mail test outbox (console/locmem backend)
rather than mocking send_mail directly, since that's the standard Django way
to assert on dispatched mail without touching a real SMTP server.
"""

from smtplib import SMTPException
from unittest.mock import patch

import pytest

from django.core import mail
from django.urls import reverse
from rest_framework import status

from tables.throttles import NotifyEmailThrottle
from tests.error_envelope import details_by_attr, error_codes
from tests.fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.usefixtures("pin_throttle_clock")


def _url():
    return reverse("notify-email")


@pytest.mark.django_db
def test_sends_email_and_returns_200(auth_client, mailoutbox):
    response = auth_client.post(
        _url(),
        {"to": "ops@example.com", "subject": "Heads up", "message": "Build is done."},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["sent"] is True
    assert len(mail.outbox) == 1
    sent = mail.outbox[0]
    assert sent.to == ["ops@example.com"]
    assert sent.subject == "Heads up"
    assert sent.body == "Build is done."


@pytest.mark.django_db
def test_defaults_subject_when_not_supplied(auth_client, mailoutbox):
    response = auth_client.post(
        _url(),
        {"to": "ops@example.com", "message": "Build is done."},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert mail.outbox[0].subject == "EpicStaff notification"


@pytest.mark.django_db
def test_a_mail_transport_failure_is_502_without_the_transports_text(auth_client):
    transport_text = "535 authentication failed for relay@smtp.internal.example"

    with patch(
        "tables.services.notification_email_sender.send_mail",
        side_effect=SMTPException(transport_text),
    ):
        response = auth_client.post(
            _url(), {"to": "ops@example.com", "message": "Build is done."}, format="json"
        )

    assert response.status_code == status.HTTP_502_BAD_GATEWAY, response.content
    assert error_codes(response.json()) == ["notification_email_not_sent"]
    assert details_by_attr(response.json()) == {None: ["The notification email could not be sent."]}
    assert "smtp.internal.example" not in response.content.decode()


@pytest.mark.django_db
def test_invalid_email_address_rejected(auth_client, mailoutbox):
    response = auth_client.post(
        _url(),
        {"to": "not-an-email", "message": "Build is done."},
        format="json",
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert [item["attr"] for item in response.json()["errors"]] == ["to"]


@pytest.mark.django_db
def test_missing_message_rejected(auth_client, mailoutbox):
    response = auth_client.post(
        _url(),
        {"to": "ops@example.com"},
        format="json",
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_unauthenticated_request_is_refused_and_sends_nothing(api_client, mailoutbox):
    """NotifyEmailView declares IsAuthenticated itself -- there's no per-org
    resource here, just "does the caller hold a valid API key/JWT at all" --
    so the refusal holds even under `tests/settings.py`, which empties DRF's
    default permission classes for the whole suite."""
    response = api_client.post(
        _url(),
        {"to": "ops@example.com", "message": "Build is done."},
        format="json",
    )
    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert len(mail.outbox) == 0


@pytest.mark.django_db
def test_throttle_blocks_after_limit_and_sends_no_mail(auth_client, monkeypatch):
    """NotifyEmailThrottle caps how many notification emails a single
    authenticated user can send per window (review finding: the endpoint had
    no throttling and was usable as an authenticated mail relay -- any
    prompt-injected agent or leaked API key could otherwise spam unlimited
    external addresses via notification_tool).

    `SimpleRateThrottle.THROTTLE_RATES` is read from DRF's `api_settings` once
    at class-definition time, so `override_settings` on `REST_FRAMEWORK` does
    NOT retroactively change it -- monkeypatching the class attribute directly
    is the reliable way to shrink the rate for this test without needing 10
    real calls against the production default. `send_mail` is mocked directly
    (rather than relying on the mailoutbox fixture used by the tests above) so
    we can assert it is never invoked once the throttle trips."""
    monkeypatch.setattr(
        NotifyEmailThrottle, "THROTTLE_RATES", {"notify_email": "2/hour"}
    )

    with patch("tables.services.notification_email_sender.send_mail") as mock_send_mail:
        for _ in range(2):
            resp = auth_client.post(
                _url(),
                {"to": "ops@example.com", "message": "Build is done."},
                format="json",
            )
            assert resp.status_code == status.HTTP_200_OK, resp.content

        resp = auth_client.post(
            _url(),
            {"to": "ops@example.com", "message": "Build is done."},
            format="json",
        )
        assert resp.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert "Retry-After" in resp.headers
        assert mock_send_mail.call_count == 2
