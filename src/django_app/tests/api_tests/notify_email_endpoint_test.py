"""POST /api/notify/email/, asserted through Django's mail test outbox."""

import pytest

from django.core import mail
from django.urls import reverse
from rest_framework import status

from tables.throttles import NotifyEmailThrottle
from tests.error_envelope import details_by_attr, error_codes
from tests.fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.usefixtures("pin_throttle_clock")

PAYLOAD = {"to": "ops@example.com", "subject": "Heads up", "message": "Build is done."}


@pytest.mark.django_db
def test_sends_email_and_returns_200(auth_client, mailoutbox):
    response = auth_client.post(reverse("notify-email"), PAYLOAD, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["sent"] is True
    assert len(mail.outbox) == 1
    sent = mail.outbox[0]
    assert (sent.to, sent.subject, sent.body) == (
        ["ops@example.com"],
        "Heads up",
        "Build is done.",
    )


@pytest.mark.django_db
def test_throttle_blocks_after_limit_and_sends_no_mail(
    auth_client, mailoutbox, monkeypatch
):
    """The throttle keeps the endpoint from being an unlimited authenticated mail relay.
    THROTTLE_RATES is read once at class definition, so the class attribute is patched."""
    monkeypatch.setattr(
        NotifyEmailThrottle, "THROTTLE_RATES", {"notify_email": "2/hour"}
    )

    for _ in range(2):
        response = auth_client.post(reverse("notify-email"), PAYLOAD, format="json")
        assert response.status_code == status.HTTP_200_OK, response.content
    response = auth_client.post(reverse("notify-email"), PAYLOAD, format="json")

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert "Retry-After" in response.headers
    assert len(mail.outbox) == 2
