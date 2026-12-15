"""The networks of Django's own container, read from an injected `/proc`: every IPv4 route but the
default one and its gateways, each IPv6 interface's prefix and gateway, never loopback or
link-local; nothing on a host without these files."""

import ipaddress
import tempfile
from pathlib import Path

import pytest
from plugins.market.container_networks import container_networks

# A container on two compose networks (172.18/16 and 172.19/16), its default route through the
# first one's gateway; addresses in the kernel's little-endian hex.
ROUTE = """Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT
eth0\t00000000\t010012AC\t0003\t0\t0\t0\t00000000\t0\t0\t0
eth0\t000012AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0
eth1\t000013AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0
"""
IF_INET6 = """00000000000000000000000000000001 01 80 10 80       lo
fd00000000000000000000000000000a 02 40 00 80     eth0
fe800000000000000000000000000002 02 40 20 80     eth0
"""
IPV6_ROUTE = """00000000000000000000000000000000 00 00000000000000000000000000000000 00 fd000000000000000000000000000001 00000400 00000001 00000000 00000003     eth0
00000000000000000000000000000000 00 00000000000000000000000000000000 00 fe800000000000000000000000000001 00000400 00000001 00000000 00000003     eth0
00000000000000000000000000000001 80 00000000000000000000000000000000 00 00000000000000000000000000000000 00000000 00000001 00000000 00000001       lo
"""


def _proc(**files: str) -> Path:
    root = Path(tempfile.mkdtemp(prefix="proc-"))
    (root / "net").mkdir()
    for name, text in files.items():
        (root / "net" / name).write_text(text)
    return root


def test_the_ipv4_subnets_and_the_gateway_are_read_and_the_default_route_is_not():
    networks = container_networks(_proc(route=ROUTE))

    assert networks == (
        ipaddress.ip_network("172.18.0.1/32"),
        ipaddress.ip_network("172.18.0.0/16"),
        ipaddress.ip_network("172.19.0.0/16"),
    )


def test_ipv6_interface_prefixes_and_gateways_are_read_without_loopback_or_link_local():
    networks = container_networks(_proc(if_inet6=IF_INET6, ipv6_route=IPV6_ROUTE))

    assert networks == (ipaddress.ip_network("fd00::/64"), ipaddress.ip_network("fd00::1/128"))


def test_a_host_without_proc_knows_none_of_its_networks():
    assert container_networks(Path(tempfile.mkdtemp(prefix="no-proc-"))) == ()


@pytest.mark.skipif(not Path("/proc/net/route").exists(), reason="this host has no /proc (macOS)")
def test_the_real_proc_of_a_linux_host_is_read_without_error():
    assert all(network.prefixlen > 0 for network in container_networks())
