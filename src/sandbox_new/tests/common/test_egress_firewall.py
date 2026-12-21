"""The egress ruleset a source-archive build runs behind.

A custom library's build backend is arbitrary code that the manager runs as its build
user. These rules decide where that code can connect: the manager's own API (uvicorn on
0.0.0.0, so on every loopback address, Docker's DNS address 127.0.0.11 included), its
own container address, the databases, Redis and storage on the private Docker network
and cloud metadata must all be closed, while DNS and the public internet (PyPI, for
build requirements) stay open.

The rules are judged by what they do to a packet, not by their text: ``verdict`` walks
the `iptables-restore` input first-match, the way the kernel does, so a reordering or a
rewording that keeps the policy keeps these tests green.
"""

import ipaddress
from dataclasses import dataclass

import pytest

from common.egress_firewall import build_ipv4_rules, build_ipv6_rules

BUILD_UID = 1001
BUILD_CHAIN = "SOURCE_BUILD_EGRESS"
DOCKER_DNS = "127.0.0.11"
# Under podman or the default bridge the resolver is a private address.
PRIVATE_NAMESERVER = "10.89.0.1"


@dataclass(frozen=True)
class Packet:
    """One outgoing packet as the filter table sees it.

    `destination` and `port` are after the nat table's DNAT; `original_destination` and
    `original_port` are what the process addressed (conntrack's original tuple), the same
    unless DNAT rewrote them, as Docker does for its DNS on 127.0.0.11:53.
    """

    destination: str
    interface: str
    protocol: str = "tcp"
    port: int = 443
    original_destination: str | None = None
    original_port: int | None = None

    @property
    def addressed_destination(self) -> str:
        return self.original_destination or self.destination

    @property
    def addressed_port(self) -> int:
        return self.port if self.original_port is None else self.original_port


def verdict(rules: str, *, uid: int, **packet_fields) -> str:
    """Return ACCEPT or REJECT for one outgoing packet, evaluating `rules` first-match.

    Understands the matches these rulesets use: `-o` (optionally negated), `-d`, `-p`,
    `--dport`, conntrack's `--ctorigdst`/`--ctorigdstport` and the OUTPUT jump on
    `--uid-owner`. A packet no rule decides is accepted, as the OUTPUT policy is ACCEPT.
    """
    packet = Packet(**packet_fields)
    lines = rules.splitlines()
    for output_rule in lines:
        if not output_rule.startswith("-A OUTPUT "):
            continue
        if f"--uid-owner {uid} " not in f"{output_rule} ":
            continue
        target = _match(output_rule, packet)
        if target in ("ACCEPT", "REJECT"):
            return target
        if target is not None:
            chain_verdict = _walk_chain(lines, target, packet)
            if chain_verdict is not None:
                return chain_verdict
    return "ACCEPT"


def _walk_chain(lines, chain, packet):
    for line in lines:
        if not line.startswith(f"-A {chain} "):
            continue
        target = _match(line, packet)
        if target is not None:
            return target
    return None


def _match(line, packet):
    """The rule's target when the packet matches every condition of `line`, else None."""
    tokens = line.split()[2:]
    target = None
    negate = False
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "!":
            negate = True
            index += 1
            continue
        if token in ("-m", "--uid-owner", "--reject-with"):
            index += 2
            negate = False
            continue
        if token == "owner":
            index += 1
            continue
        value = tokens[index + 1]
        if token == "-o":
            matched = packet.interface == value
        elif token == "-d":
            matched = ipaddress.ip_address(packet.destination) in ipaddress.ip_network(value)
        elif token == "-p":
            matched = packet.protocol == value
        elif token == "--dport":
            matched = packet.port == int(value)
        elif token == "--ctorigdst":
            matched = ipaddress.ip_address(packet.addressed_destination) in ipaddress.ip_network(
                value
            )
        elif token == "--ctorigdstport":
            matched = packet.addressed_port == int(value)
        elif token == "-j":
            target = value
            matched = True
        else:
            raise AssertionError(f"verdict() does not understand {token!r} in {line!r}")
        if matched == negate:
            return None
        negate = False
        index += 2
    return target


@pytest.fixture
def build_rules() -> str:
    return build_ipv4_rules(
        uid=BUILD_UID,
        chain=BUILD_CHAIN,
        nameservers=(DOCKER_DNS, PRIVATE_NAMESERVER),
        open_loopback=False,
        allowed_endpoints=(),
        block_internet=False,
    )


# The random port Docker's nat table DNATs 127.0.0.11:53 to.
DOCKER_DNS_NAT_PORT = 41234
# The manager's API port; uvicorn listens on 0.0.0.0.
MANAGER_API_PORT = 8090


@pytest.mark.parametrize(
    ("destination", "interface", "protocol", "port", "original_port", "expected"),
    [
        # Docker's DNS is DNATed to a random port before the filter sees it; the
        # build addressed port 53, over UDP or (for large answers) TCP.
        pytest.param(
            DOCKER_DNS, "lo", "udp", DOCKER_DNS_NAT_PORT, 53, "ACCEPT", id="docker-dns-udp"
        ),
        pytest.param(
            DOCKER_DNS, "lo", "tcp", DOCKER_DNS_NAT_PORT, 53, "ACCEPT", id="docker-dns-tcp"
        ),
        # Any other port on Docker's DNS address is loopback, where the manager's API
        # answers: addressed directly, nothing rewrites it.
        pytest.param(
            DOCKER_DNS, "lo", "tcp", MANAGER_API_PORT, None, "REJECT",
            id="manager-api-via-docker-dns-address",
        ),
        # The resolver's real port, addressed directly rather than through the DNAT.
        pytest.param(
            DOCKER_DNS, "lo", "tcp", DOCKER_DNS_NAT_PORT, None, "REJECT",
            id="docker-dns-nat-port-addressed-directly",
        ),
        pytest.param("127.0.0.1", "lo", "udp", 53, None, "REJECT", id="loopback-53-not-a-resolver"),
        pytest.param(PRIVATE_NAMESERVER, "eth0", "udp", 53, None, "ACCEPT", id="private-dns-udp"),
        pytest.param(PRIVATE_NAMESERVER, "eth0", "tcp", 53, None, "ACCEPT", id="private-dns-tcp"),
        pytest.param("151.101.0.223", "eth0", "tcp", 443, None, "ACCEPT", id="pypi"),
        pytest.param("127.0.0.1", "lo", "tcp", 8090, None, "REJECT", id="manager-api-on-loopback"),
        pytest.param("127.0.0.53", "lo", "udp", 53, None, "REJECT", id="other-loopback-address"),
        # The container's own address is routed over lo, not eth0.
        pytest.param("172.20.0.3", "lo", "tcp", 8090, None, "REJECT", id="own-container-address"),
        pytest.param(PRIVATE_NAMESERVER, "eth0", "tcp", 5432, None, "REJECT", id="nameserver-off-53"),
        pytest.param("172.20.0.5", "eth0", "tcp", 9000, None, "REJECT", id="storage"),
        pytest.param("172.20.0.7", "eth0", "tcp", 5432, None, "REJECT", id="crewdb"),
        pytest.param("172.20.0.8", "eth0", "tcp", 6379, None, "REJECT", id="redis"),
        pytest.param("169.254.169.254", "eth0", "tcp", 80, None, "REJECT", id="cloud-metadata"),
        pytest.param("168.63.129.16", "eth0", "tcp", 80, None, "REJECT", id="azure-wireserver"),
        pytest.param("0.0.0.1", "eth0", "tcp", 80, None, "REJECT", id="this-network"),
        pytest.param("10.1.2.3", "eth0", "tcp", 80, None, "REJECT", id="10/8"),
        pytest.param("100.64.0.1", "eth0", "tcp", 80, None, "REJECT", id="shared-address-space"),
        pytest.param("192.0.0.1", "eth0", "tcp", 80, None, "REJECT", id="ietf-protocol"),
        pytest.param("192.168.1.10", "eth0", "tcp", 80, None, "REJECT", id="192.168/16"),
        pytest.param("198.18.0.1", "eth0", "tcp", 80, None, "REJECT", id="benchmarking"),
        pytest.param("224.0.0.251", "eth0", "udp", 5353, None, "REJECT", id="multicast"),
        pytest.param("240.0.0.1", "eth0", "tcp", 80, None, "REJECT", id="reserved"),
    ],
)
def test_the_build_user_reaches_only_dns_and_the_public_internet(
    build_rules, destination, interface, protocol, port, original_port, expected
):
    assert (
        verdict(
            build_rules,
            uid=BUILD_UID,
            destination=destination,
            interface=interface,
            protocol=protocol,
            port=port,
            original_port=original_port,
        )
        == expected
    )


def test_a_loopback_resolver_other_than_dockers_keeps_dns_and_nothing_else():
    """systemd-resolved's stub (127.0.0.53) in resolv.conf: DNS to it works, its other
    ports are closed like the rest of loopback."""
    rules = build_ipv4_rules(
        uid=BUILD_UID,
        chain=BUILD_CHAIN,
        nameservers=("127.0.0.53",),
        open_loopback=False,
        allowed_endpoints=(),
        block_internet=False,
    )

    def build_user(**packet):
        return verdict(rules, uid=BUILD_UID, interface="lo", destination="127.0.0.53", **packet)

    assert build_user(protocol="udp", port=53) == "ACCEPT"
    assert build_user(protocol="tcp", port=53) == "ACCEPT"
    assert build_user(protocol="tcp", port=MANAGER_API_PORT) == "REJECT"


def test_the_build_rules_leave_other_users_traffic_alone(build_rules):
    """The manager itself (root) still talks to its database and its own API."""
    for destination, interface in (("127.0.0.1", "lo"), ("172.20.0.7", "eth0")):
        assert (
            verdict(build_rules, uid=0, destination=destination, interface=interface)
            == "ACCEPT"
        )


def test_with_open_loopback_the_whole_loopback_stays_open():
    """The worker's shape: loopback is not filtered at all."""
    rules = build_ipv4_rules(
        uid=1000,
        chain="SANDBOX_EGRESS",
        nameservers=(DOCKER_DNS,),
        open_loopback=True,
        allowed_endpoints=(("172.20.0.5", 9000),),
        block_internet=True,
    )

    assert verdict(rules, uid=1000, destination="127.0.0.1", interface="lo") == "ACCEPT"
    assert (
        verdict(rules, uid=1000, destination="172.20.0.5", interface="eth0", port=9000)
        == "ACCEPT"
    )
    assert verdict(rules, uid=1000, destination="151.101.0.223", interface="eth0") == "REJECT"


@pytest.mark.parametrize("interface", ["lo", "eth0"])
def test_the_build_users_ipv6_is_rejected_on_every_interface(interface):
    rules = build_ipv6_rules(uid=BUILD_UID, allow_loopback=False)

    assert (
        verdict(rules, uid=BUILD_UID, destination="::1", interface=interface) == "REJECT"
    )
    assert verdict(rules, uid=0, destination="::1", interface=interface) == "ACCEPT"
