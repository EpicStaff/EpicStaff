"""Whether Telegram and Twilio can call a webhook trigger: both need a public https address."""

import ipaddress
from urllib.parse import urlsplit

from django.conf import settings
from tables.models.webhook_models import ProviderType, WebhookTrigger

TELEGRAM_NEEDS_PUBLIC_HTTPS = (
    "Telegram needs a public https address. Set WEBHOOK_PUBLIC_BASE_URL to this "
    "server's https address, or use Ngrok."
)
TWILIO_NEEDS_PUBLIC_HTTPS = (
    "Twilio needs a public https address. Set WEBHOOK_PUBLIC_BASE_URL to this "
    "server's https address, or use Ngrok."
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
    """A direct trigger is called on this server's public address; an ngrok tunnel's
    address is always public https."""

    if trigger.provider_type != ProviderType.DIRECT:
        return True
    return is_public_https_url(settings.WEBHOOK_PUBLIC_BASE_URL)
