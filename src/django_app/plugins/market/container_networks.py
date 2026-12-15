"""The networks this container sits on: the subnets of its own interfaces and their gateways.

A market source on the internal network may be at a private address, and the containers of
EpicStaff itself (redis, crewdb, storage, opensearch) and the Docker host's bridge gateway are
at private addresses too. Every address in these networks is refused for every market source
(`market_address_rule.AddressRule`), whatever PLUGINS_MARKET_INTERNAL_NETWORKS says, so no
market address, a service name included, can reach EpicStaff's own services.

Read from Linux's `/proc` each time, so a network attached after start-up counts at once:
- `/proc/net/route`: every IPv4 route but the default one is a network this container reaches
  directly or through a specific gateway, and every gateway is refused itself;
- `/proc/net/if_inet6`: the IPv6 address and prefix of each interface but loopback;
- `/proc/net/ipv6_route`: the IPv6 gateways.

A host without `/proc` (Django run outside Docker on a developer's macOS machine) has no such
file: none of its networks are known, and only the fixed rules apply. Under compose django_app
always runs on Linux, where the files exist.
"""

import ipaddress
import sys
from pathlib import Path

from plugins.configuration.market_internal_networks import Network

PROC = Path("/proc")
_LOOPBACK_INTERFACE = "lo"
_DEFAULT_ROUTES = (ipaddress.ip_network("0.0.0.0/0"), ipaddress.ip_network("::/0"))


def container_networks(proc: Path = PROC) -> tuple[Network, ...]:
    """The subnets of this container's interfaces and their gateways (each a /32 or /128).

    Empty where `proc` has none of the files (see the module's docstring). A file that cannot
    be parsed is a bug in this reader, not a reason to allow more: its error is raised.
    """
    networks: list[Network] = []
    for reader, name in (
        (_ipv4_routes, "net/route"),
        (_ipv6_interfaces, "net/if_inet6"),
        (_ipv6_gateways, "net/ipv6_route"),
    ):
        path = proc / name
        try:
            text = path.read_text()
        except FileNotFoundError:
            continue
        networks.extend(reader(text))
    unique: list[Network] = []
    for network in networks:
        if network not in unique and network not in _DEFAULT_ROUTES:
            unique.append(network)
    return tuple(unique)


def _ipv4(hex_text: str) -> ipaddress.IPv4Address:
    # The kernel prints each address as the 32-bit value in this machine's byte order.
    return ipaddress.IPv4Address(int.from_bytes(bytes.fromhex(hex_text), sys.byteorder))


def _ipv4_routes(text: str) -> list[Network]:
    networks: list[Network] = []
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8:
            continue
        destination, gateway, mask = _ipv4(fields[1]), _ipv4(fields[2]), _ipv4(fields[7])
        if int(mask):
            networks.append(ipaddress.IPv4Network(f"{destination}/{mask}", strict=False))
        if int(gateway):
            networks.append(ipaddress.IPv4Network(f"{gateway}/32"))
    return networks


def _ipv6(hex_text: str) -> ipaddress.IPv6Address:
    return ipaddress.IPv6Address(bytes.fromhex(hex_text))


def _ipv6_interfaces(text: str) -> list[Network]:
    networks: list[Network] = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 6 or fields[5] == _LOOPBACK_INTERFACE:
            continue
        address, prefix = _ipv6(fields[0]), int(fields[2], 16)
        if not address.is_link_local:
            networks.append(ipaddress.IPv6Network(f"{address}/{prefix}", strict=False))
    return networks


def _ipv6_gateways(text: str) -> list[Network]:
    networks: list[Network] = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 10 or fields[9] == _LOOPBACK_INTERFACE:
            continue
        gateway = _ipv6(fields[4])
        if int(gateway) and not gateway.is_link_local:
            networks.append(ipaddress.IPv6Network(f"{gateway}/128"))
    return networks
