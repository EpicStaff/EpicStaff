"""Which addresses Telegram and Twilio can call: public https only."""

import pytest
from tables.models.webhook_models import WebhookTrigger
from tables.services.webhook_reachability import (
    is_public_https_url,
    trigger_has_public_https_url,
)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://staff.example.com:8443", True),
        ("https://[2001:4860:4860::8888]", True),
        # A fully qualified name ending in a dot is the same host.
        ("https://staff.example.com.", True),
        # Not https.
        ("http://staff.example.com", False),
        (None, False),
        # This machine.
        ("https://LOCALHOST:8443", False),
        ("https://127.0.0.1", False),
        ("https://[::1]", False),
        ("https://staff.localhost.", False),
        # Private, link-local and unspecified addresses.
        ("https://10.0.0.5", False),
        ("https://169.254.169.254", False),
        ("https://[fd00::1]", False),
        ("https://0.0.0.0", False),
        # Names only an internal network resolves.
        ("https://epicstaff-nginx:8083", False),
        ("https://printer.local", False),
        ("https://api.internal", False),
        # No host at all.
        ("https://", False),
    ],
)
def test_only_a_public_https_address_is_callable(url, expected):
    assert is_public_https_url(url) is expected


@pytest.mark.parametrize(
    ("public_base_url", "expected"),
    [("https://staff.example.com", True), ("http://localhost", False)],
)
def test_every_trigger_is_as_reachable_as_the_server_address(settings, public_base_url, expected):
    settings.WEBHOOK_PUBLIC_BASE_URL = public_base_url
    trigger = WebhookTrigger(path="orders")

    assert trigger_has_public_https_url(trigger) is expected
