"""Which addresses Telegram and Twilio can call: public https only."""

import pytest
from tables.models.webhook_models import ProviderType, WebhookTrigger
from tables.services.webhook_reachability import (
    is_public_https_url,
    trigger_has_public_https_url,
)


@pytest.mark.parametrize(
    "url",
    [
        "https://staff.example.com",
        "https://staff.example.com:8443",
        "https://STAFF.Example.com",
        "https://8.8.8.8",
        "https://[2001:4860:4860::8888]",
        # A fully qualified name ending in a dot is the same host.
        "https://staff.example.com.",
    ],
)
def test_public_https_address_is_accepted(url):
    assert is_public_https_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        # Not https.
        "http://staff.example.com",
        "http://localhost",
        "ftp://staff.example.com",
        "staff.example.com",
        "",
        None,
        # This machine.
        "https://localhost",
        "https://LOCALHOST:8443",
        "https://127.0.0.1",
        "https://[::1]",
        # The same hosts written as fully qualified names, ending in a dot.
        "https://localhost.",
        "https://staff.localhost.",
        # Private, link-local and unspecified addresses.
        "https://10.0.0.5",
        "https://172.16.0.1",
        "https://192.168.1.10",
        "https://169.254.169.254",
        "https://[fd00::1]",
        "https://0.0.0.0",
        # Names only an internal network resolves.
        "https://django_app",
        "https://epicstaff-nginx:8083",
        "https://staff.localhost",
        "https://printer.local",
        "https://api.internal",
        # No host at all.
        "https://",
    ],
)
def test_address_the_internet_cannot_call_over_https_is_refused(url):
    assert is_public_https_url(url) is False


@pytest.mark.parametrize(
    ("provider_type", "public_base_url", "expected"),
    [
        (ProviderType.DIRECT, "https://staff.example.com", True),
        (ProviderType.DIRECT, "http://staff.example.com", False),
        (ProviderType.DIRECT, "http://localhost", False),
        # WEBHOOK_PUBLIC_BASE_URL is not set.
        (ProviderType.DIRECT, None, False),
        # A tunnel has its own public https address, whatever this server's is.
        (ProviderType.NGROK, "http://localhost", True),
        # No provider is another refusal's business, not this one's.
        (None, "http://localhost", True),
    ],
)
def test_only_a_direct_trigger_depends_on_the_server_address(
    settings, provider_type, public_base_url, expected
):
    settings.WEBHOOK_PUBLIC_BASE_URL = public_base_url
    trigger = WebhookTrigger(path="orders", provider_type=provider_type)

    assert trigger_has_public_https_url(trigger) is expected
