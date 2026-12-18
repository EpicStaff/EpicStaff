from urllib.parse import urlparse

from django.core.exceptions import ValidationError

# Lowercase only: fastmcp infers the transport from a case-sensitive prefix, so
# "HTTPS://..." would be treated as a local script path, not a URL.
ALLOWED_TRANSPORT_PREFIXES = ("http://", "https://")
INVALID_TRANSPORT_MESSAGE = "Transport must be an http:// or https:// URL with a host."
CREDENTIALS_IN_TRANSPORT_MESSAGE = (
    "Do not put a user name or password in the server URL: it is stored and shown in "
    "clear. Store the credential as a secret and pick it as the auth secret instead."
)


def validate_mcp_transport_url(value: str) -> None:
    """Reject an MCP transport that is not an http(s) URL with a host, or that carries userinfo.

    fastmcp treats a filesystem path or a non-URL string as a local script and spawns
    it as a process. Django's URLValidator is not used because it rejects single-label
    hosts such as ``http://mcp-server:8000/sse`` that are normal inside docker networks.

    A user name or password in the URL would be stored, returned by the API and
    exported in clear, unlike an auth secret. A key in the query string is not
    refused: it cannot be told apart from an ordinary query parameter.
    """
    if not value.startswith(ALLOWED_TRANSPORT_PREFIXES):
        raise ValidationError(INVALID_TRANSPORT_MESSAGE, code="invalid_transport")
    try:
        parsed = urlparse(value)
    except ValueError as exc:
        # urlparse raises on malformed input such as an unclosed IPv6 bracket.
        raise ValidationError(INVALID_TRANSPORT_MESSAGE, code="invalid_transport") from exc
    if not parsed.netloc:
        raise ValidationError(INVALID_TRANSPORT_MESSAGE, code="invalid_transport")
    if "@" in parsed.netloc:
        raise ValidationError(CREDENTIALS_IN_TRANSPORT_MESSAGE, code="credentials_in_transport")
