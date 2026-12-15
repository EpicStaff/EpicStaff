"""Whether Twilio can call this server's voice channels: it needs a public https address.

Twilio calls a voice channel's `/voice/<token>` address on this server's
`WEBHOOK_PUBLIC_BASE_URL`.
"""

from django.conf import settings
from tables.services.webhook_reachability import is_public_https_url

TWILIO_NEEDS_PUBLIC_HTTPS = (
    "Twilio needs a public https address. Set WEBHOOK_PUBLIC_BASE_URL to this "
    "server's https address."
)


def twilio_voice_url_error() -> str | None:
    """Why Twilio cannot call this server's voice channels, or None when it can."""
    if is_public_https_url(settings.WEBHOOK_PUBLIC_BASE_URL):
        return None
    return TWILIO_NEEDS_PUBLIC_HTTPS
