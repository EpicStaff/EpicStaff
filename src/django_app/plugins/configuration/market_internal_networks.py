"""The server administrator's switch for markets on the internal network
(`PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED`, `PLUGINS_MARKET_INTERNAL_NETWORKS`).

EpicStaff fetches markets from public internet addresses only, so a market address a SuperAdmin
types can never make it probe the network it runs in. With the switch on, a SuperAdmin may mark
a market source as on the internal network, and every address of such a source must fall inside
one of the networks listed; the list is required with the switch on (plugins.E015), so there is
no "any private address" mode. Both come from the environment alone, so no SuperAdmin can widen
them.
"""

import ipaddress

from django.conf import settings

ENABLED_SETTING = "PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED"
NETWORKS_SETTING = "PLUGINS_MARKET_INTERNAL_NETWORKS"
# The value env.yaml gives the list: docker compose refuses an empty variable.
NO_NETWORKS = "none"

Network = ipaddress.IPv4Network | ipaddress.IPv6Network

# A network overlapping one of these could let an internal-network market reach this machine
# or the cloud metadata service; the fetcher refuses those addresses anyway, and the start-up
# check refuses a list that suggests otherwise.
_NEVER_INTERNAL = tuple(
    ipaddress.ip_network(network)
    for network in ("127.0.0.0/8", "::1/128", "169.254.0.0/16", "fe80::/10", "0.0.0.0/32", "::/128")
)


def internal_networks_enabled() -> bool:
    return settings.PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED


def internal_network_entries(value: str | None) -> list[str]:
    """The comma-separated entries of `value`, each stripped; none for an empty value or `none`."""
    text = (value or "").strip()
    if text in ("", NO_NETWORKS):
        return []
    return [entry.strip() for entry in text.split(",")]


def internal_network_problem(entry: str) -> str | None:
    """Why `entry` cannot be an internal network, or None for a CIDR that leaves out loopback,
    link-local and unspecified addresses. The result completes a sentence that begins with the
    entry."""
    try:
        network = ipaddress.ip_network(entry, strict=True)
    except ValueError:
        return "is not a network in CIDR form with its host bits zero, such as 192.168.0.0/16"
    if network.prefixlen == 0:
        return "covers every address"
    if any(
        network.overlaps(never) for never in _NEVER_INTERNAL if never.version == network.version
    ):
        return "covers loopback, link-local or unspecified addresses"
    return None


def market_internal_networks() -> tuple[Network, ...]:
    """The networks in PLUGINS_MARKET_INTERNAL_NETWORKS, read on every call.

    An entry the plugins.E015 start-up check refuses is left out rather than trusted, and an
    empty list allows no address at all.
    """
    entries = internal_network_entries(settings.PLUGINS_MARKET_INTERNAL_NETWORKS)
    return tuple(
        ipaddress.ip_network(entry) for entry in entries if internal_network_problem(entry) is None
    )
