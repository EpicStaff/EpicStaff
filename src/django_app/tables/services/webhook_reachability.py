"""Whether Telegram and Twilio can call a webhook trigger: both need a public https address."""

import ipaddress
from urllib.parse import urlsplit

from tables.models.webhook_models import WebhookTrigger

TELEGRAM_NEEDS_PUBLIC_HTTPS = (
    "Telegram needs a public https address. Set WEBHOOK_PUBLIC_BASE_URL to this "
    "server's https address."
)
TWILIO_NEEDS_PUBLIC_HTTPS = (
    "Twilio needs a public https address. Set WEBHOOK_PUBLIC_BASE_URL to this "
    "server's https address."
)

_INTERNAL_HOST_SUFFIXES = (".localhost", ".local", ".internal")


def is_public_https_url(url: str | None) -> bool:
    """True for an https address the internet can reach, judged by its text alone.

    Refused: any scheme but https, loopback, private and link-local IP addresses,
    `localhost`, single-label hosts (Docker service names) and the internal suffixes.
    No DNS lookup is made, so a public name that resolves to a private address passes.
    """
    if not url:
        return False

    parts = urlsplit(url)
    # A fully qualified name may end in a dot ("localhost."): the same host.
    host = (parts.hostname or "").rstrip(".")
    if parts.scheme != "https" or not host:
        return False

    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        pass

    return not (host == "localhost" or "." not in host or host.endswith(_INTERNAL_HOST_SUFFIXES))


def trigger_has_public_https_url(trigger: WebhookTrigger) -> bool:
    """Whether the trigger's address, this server's public address, is public https."""
    return is_public_https_url(trigger.get_webhook_url())
