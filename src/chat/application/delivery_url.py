"""Which delivery URLs a desk may push to.

A desk's delivery URL makes the chat service send requests where an operator says, from inside
EpicStaff's network, so by default it must name a public HTTPS host: no IP literal, and every
address the host resolves to global. The delivery loop checks the addresses again at send time,
since DNS can change after the URL was accepted.
"""

import ipaddress
import socket
from typing import NoReturn
from urllib.parse import urlsplit

from domain.errors import InvalidFieldError

from application.ports import AbstractHostResolver

DELIVERY_URL_MAX_LENGTH = 2048
FIELD = "delivery_url"


def is_public_address(address: str) -> bool:
    """Whether a push may go to `address`: a global address, the IPv4 one an IPv4-mapped IPv6
    address stands for included. Anything unparsable is not."""
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    return parsed.is_global


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            # The resolver also reads short and numeric forms ("134744072", "0x8080808") as IPv4.
            socket.inet_aton(host)
        except OSError:
            return False
    return True


async def check_delivery_url(
    url: str, *, resolver: AbstractHostResolver, allow_private: bool
) -> None:
    """Refuse a delivery URL the service must not push to.

    Always refused: longer than DELIVERY_URL_MAX_LENGTH, not an absolute http(s) URL with a
    host and a valid port, or a host name that does not resolve. Unless `allow_private`: http,
    an IP literal, and a host with any address that is not global (private, loopback,
    link-local, carrier-grade NAT, reserved...).

    Args:
        allow_private: CHAT_DELIVERY_ALLOW_PRIVATE_URLS, for local testing only.

    Raises:
        InvalidFieldError: On `delivery_url`, saying why.
    """
    if len(url) > DELIVERY_URL_MAX_LENGTH:
        _refuse(f"At most {DELIVERY_URL_MAX_LENGTH} characters.")
    try:
        parts = urlsplit(url)
        _ = parts.port  # Raises ValueError on a non-numeric or out-of-range port.
    except ValueError:
        _refuse("Not a valid URL.")
    schemes = ("https", "http") if allow_private else ("https",)
    if parts.scheme not in schemes or not parts.hostname:
        _refuse("Must be an https:// URL with a host.")
    host = parts.hostname
    if _is_ip_literal(host):
        if not allow_private:
            _refuse("Must name a host, not an IP address.")
        return
    try:
        addresses = await resolver.resolve(host)
    except OSError:
        _refuse(f"The host {host} does not resolve.")
    if not addresses:
        _refuse(f"The host {host} does not resolve.")
    if not allow_private and not all(is_public_address(address) for address in addresses):
        _refuse(
            f"The host {host} resolves to an address that is not public; pushes go only to "
            "public addresses."
        )


def _refuse(message: str) -> NoReturn:
    raise InvalidFieldError(FIELD, message)
