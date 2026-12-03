"""Whether Telegram and Twilio can call this server: both need a public https address.

Telegram calls a webhook trigger; Twilio calls a voice channel's `/voice/<token>` address.
Both are on this server's `WEBHOOK_PUBLIC_BASE_URL`.
"""

import ipaddress
from urllib.parse import urlsplit

from django.conf import settings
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


def twilio_voice_url_error() -> str | None:
    """Why Twilio cannot call this server's voice channels, or None when it can."""
    if is_public_https_url(settings.WEBHOOK_PUBLIC_BASE_URL):
        return None
    return TWILIO_NEEDS_PUBLIC_HTTPS
