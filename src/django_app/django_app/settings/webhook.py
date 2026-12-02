from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

from django_app.settings import env

WEBHOOK_HOST = env.str("WEBHOOK_HOST")
WEBHOOK_PORT = env.int("WEBHOOK_PORT")
WEBHOOK_PUBLIC_BASE_URL = env.str("WEBHOOK_PUBLIC_BASE_URL")

if WEBHOOK_PUBLIC_BASE_URL is not None:
    WEBHOOK_PUBLIC_BASE_URL = WEBHOOK_PUBLIC_BASE_URL.strip().rstrip("/")
    _parts = urlsplit(WEBHOOK_PUBLIC_BASE_URL)

    try:
        _has_valid_port = _parts.port is None or _parts.port > 0
    except ValueError:
        _has_valid_port = False

    if (
        _parts.scheme not in ("http", "https")
        or " " in _parts.netloc
        or not _parts.hostname
        or not _has_valid_port
        or _parts.username is not None
        or _parts.path
        or _parts.query
        or _parts.fragment
    ):
        raise ImproperlyConfigured(
            f"WEBHOOK_PUBLIC_BASE_URL={WEBHOOK_PUBLIC_BASE_URL!r} must be this server's public "
            "address as scheme, host and optional port, with no path, query or credentials "
            "(for example https://epicstaff.example.com)."
        )

    WEBHOOK_PUBLIC_BASE_URL = _parts.geturl()
