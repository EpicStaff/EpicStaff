"""Which addresses a market's host may resolve to, and why one was refused.

A market is reached at public internet addresses only, so a market address a SuperAdmin types can
never make EpicStaff probe the network it runs in. A source marked as on the internal network may
instead be at a private (10/8, 172.16/12, 192.168/16), shared (100.64/10) or unique-local
(fc00::/7) address inside one of PLUGINS_MARKET_INTERNAL_NETWORKS, a list the server
administrator must set; then every address must fall inside that list, public ones included.

Refused for every source, whatever the list says:
- the subnets of this container's own interfaces and their gateways (`container_networks`), so a
  service name such as `redis` or the Docker host's bridge gateway is never reached; the refusal
  does not name the address, so it cannot be used to map that network;
- loopback, link-local (169.254.169.254, fe80::/10), unspecified, multicast and reserved
  addresses: they lie outside both the public internet and `INTERNAL_NETWORKS`.
"""

import ipaddress
from dataclasses import dataclass

from plugins.configuration.market_internal_networks import (
    ENABLED_SETTING,
    NETWORKS_SETTING,
    Network,
)

Address = ipaddress.IPv4Address | ipaddress.IPv6Address

INTERNAL_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")
)


def _unmapped(address: Address) -> Address:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _within(address: Address, networks: tuple[Network, ...]) -> bool:
    address = _unmapped(address)
    return any(address in network for network in networks)


def is_public_address(address: Address) -> bool:
    """Whether `address` is on the public internet: not loopback, private, shared (100.64/10),
    link-local, site-local, multicast, reserved or unspecified, nor an IPv4-mapped form of one.

    `ipaddress` counts the deprecated IPv6 site-local range (fec0::/10) as global, but a
    network can still route it internally, so it is refused explicitly."""
    address = _unmapped(address)
    if isinstance(address, ipaddress.IPv6Address) and address.is_site_local:
        return False
    return address.is_global and not address.is_multicast and not address.is_reserved


def is_internal_network_address(address: Address) -> bool:
    """Whether `address`, or the IPv4 address it maps, is in `INTERNAL_NETWORKS`."""
    return _within(address, INTERNAL_NETWORKS)


@dataclass(frozen=True)
class AddressRule:
    """The addresses one market source may be reached at.

    Args:
        internal_network: The source is marked as on the internal network, and the server
            allows that (PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED).
        internal_networks: PLUGINS_MARKET_INTERNAL_NETWORKS. Every address of an
            internal-network source must fall inside one of them; empty allows none.
        own_networks: This container's own subnets and gateways (`container_networks`),
            refused for every source.
        internal_networks_enabled: The server switch, only to say in a refusal what would help.
    """

    internal_network: bool = False
    internal_networks: tuple[Network, ...] = ()
    own_networks: tuple[Network, ...] = ()
    internal_networks_enabled: bool = False

    def allows(self, address: Address) -> bool:
        if _within(address, self.own_networks):
            return False
        if not self.internal_network:
            return is_public_address(address)
        if not (is_public_address(address) or is_internal_network_address(address)):
            return False
        return _within(address, self.internal_networks)

    def refusal(self, host: str, refused: Address, addresses: list[Address]) -> str:
        """Why `host` was refused for resolving to `refused`, one of `addresses`; it says what
        would let it through only when that would."""
        if _within(refused, self.own_networks):
            return (
                f"{host} resolves to an address on EpicStaff's own network, which EpicStaff never "
                "connects to for a market"
            )
        if self.internal_network:
            if is_public_address(refused) or is_internal_network_address(refused):
                return (
                    f"{host} resolves to {refused}, which is outside the networks "
                    f"{NETWORKS_SETTING} allows for markets on the internal network"
                )
            return (
                f"{host} resolves to {refused}, which EpicStaff never connects to, even for a "
                "market on the internal network: it is a loopback, link-local, multicast, "
                "reserved or unspecified address"
            )
        refusal = f"{host} resolves to {refused}, which is not a public internet address"
        marking_would_help = all(
            (is_public_address(address) or is_internal_network_address(address))
            and not _within(address, self.own_networks)
            for address in addresses
        )
        if not marking_would_help:
            return refusal
        if not self.internal_networks_enabled:
            return (
                f"{refusal}. A market on your internal network can be added only once the server "
                f"administrator enables {ENABLED_SETTING}"
            )
        return f"{refusal}. If this market is on your internal network, mark the source as such"
