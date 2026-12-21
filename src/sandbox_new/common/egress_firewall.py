"""Per-uid egress rulesets, shared by the worker's user-code firewall and the manager's
source-build firewall.

Both containers run untrusted code as a dedicated uid next to a root process whose own
traffic must stay untouched, so the rules match the socket owner's uid
(`-m owner --uid-owner`) and jump into a chain of their own. Private, link-local,
shared, reserved and multicast destinations (plus Azure's host endpoint) are rejected,
with carve-outs for DNS and for whatever endpoints the caller still allows.

Only the pure parts live here: building `iptables-restore` input, reading the resolver
and running the restore command. What each container carves out, and when it installs
the rules, is its own business (worker/infrastructure/isolation/egress_firewall.py and
manager/infrastructure/providers/build_isolation.py).
"""

import ipaddress
import subprocess
from collections.abc import Iterable
from pathlib import Path

__all__ = [
    "BLOCKED_IPV4_RANGES",
    "EgressFirewallUnavailableError",
    "build_ipv4_rules",
    "build_ipv6_rules",
    "read_ipv4_nameservers",
    "restore",
]

# 127.0.0.0/8 is deliberately absent: it is the container's own loopback and
# hosts Docker's embedded DNS (127.0.0.11), which the nat table DNATs to a
# random port before the filter table sees the packet. Loopback is handled by
# its own `-o lo` rules instead (see `open_loopback`).
# NOTE: these are the standard private/reserved ranges. A Docker daemon whose
# default-address-pools (or a compose ipam subnet) uses public-looking
# addresses puts the sandbox networks outside them, and their containers become
# reachable again.
BLOCKED_IPV4_RANGES: tuple[str, ...] = (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.0.0.0/24",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "224.0.0.0/4",
    "240.0.0.0/4",
    # Azure's host endpoint (WireServer) is a public address, so no range above
    # covers it; it hands out VM extension settings, which often hold secrets.
    "168.63.129.16/32",
)


class EgressFirewallUnavailableError(Exception):
    """The firewall could not be installed (no iptables, no CAP_NET_ADMIN, no xt_owner)."""


def build_ipv4_rules(
    *,
    uid: int,
    chain: str,
    nameservers: Iterable[str],
    open_loopback: bool,
    allowed_endpoints: Iterable[tuple[str, int]],
    block_internet: bool,
) -> str:
    """Build `iptables-restore` input rejecting `uid`'s traffic to private IPv4 ranges.

    The ACCEPT carve-outs precede the REJECTs because the chain is first-match.
    The input replaces the whole `filter` table (no `--noflush`), so applying it
    twice yields the same ruleset. That is safe because Docker only writes to
    the container netns's `nat` table, which this input does not touch.

    Args:
        chain: Name of the chain `uid`'s traffic jumps into.
        nameservers: Resolvers reachable on port 53 (UDP and TCP).
        open_loopback: True leaves all of loopback open. False rejects it, which
            closes every service listening on 127.0.0.0/8, on 0.0.0.0 or on the
            container's own address (the kernel routes all of them over `lo`), and
            keeps only DNS to the loopback `nameservers` open. That carve-out needs
            the kernel's conntrack match (xt_conntrack); without it the restore fails.
        allowed_endpoints: `(ip, port)` pairs reachable over TCP although they sit
            in a blocked range.
        block_internet: End the chain by rejecting everything else as well, so the
            carve-outs are all `uid` can reach.
    """
    nameservers = tuple(nameservers)
    lines = [
        "*filter",
        f":{chain} - [0:0]",
        f"-A OUTPUT -m owner --uid-owner {uid} -j {chain}",
    ]
    # Docker's embedded DNS (127.0.0.11) is DNATed to a random port before this
    # chain sees the packet, so a `--dport 53` carve-out never matches it; a
    # loopback rule ahead of every REJECT has to keep name resolution working.
    if open_loopback:
        lines.append(f"-A {chain} -o lo -j ACCEPT")
    else:
        # Matched on the destination the packet had before that DNAT. Port 53 is all
        # the resolver's DNAT covers; any other port on the same address reaches
        # whatever listens on 0.0.0.0 there, such as the manager's API.
        lines.extend(
            f"-A {chain} -o lo -p {protocol} -m conntrack --ctorigdst {nameserver} "
            "--ctorigdstport 53 -j ACCEPT"
            for nameserver in nameservers
            if ipaddress.ip_address(nameserver).is_loopback
            for protocol in ("udp", "tcp")
        )
        lines.append(f"-A {chain} -o lo -j REJECT --reject-with icmp-admin-prohibited")
    for nameserver in nameservers:
        for protocol in ("udp", "tcp"):
            lines.append(f"-A {chain} -d {nameserver}/32 -p {protocol} --dport 53 -j ACCEPT")
    for endpoint_ip, endpoint_port in allowed_endpoints:
        lines.append(f"-A {chain} -d {endpoint_ip}/32 -p tcp --dport {endpoint_port} -j ACCEPT")
    # admin-prohibited surfaces as "No route to host" rather than the default
    # "Connection refused", so a blocked LAN database doesn't look like it is down.
    lines.extend(
        f"-A {chain} -d {blocked_range} -j REJECT --reject-with icmp-admin-prohibited"
        for blocked_range in BLOCKED_IPV4_RANGES
    )
    if block_internet:
        lines.append(f"-A {chain} -j REJECT --reject-with icmp-admin-prohibited")
    lines.append("COMMIT")
    return "\n".join(lines) + "\n"


def build_ipv6_rules(*, uid: int, allow_loopback: bool) -> str:
    """Build `ip6tables-restore` input rejecting all of `uid`'s IPv6.

    Docker networks have no IPv6 egress by default and clients fall back to
    IPv4, so rejecting all of it loses no internet access while closing
    link-local and ULA paths to the host and other containers. With
    `allow_loopback`, `::1` and the container's own addresses stay reachable.
    """
    loopback_exception = "! -o lo " if allow_loopback else ""
    return (
        f"*filter\n-A OUTPUT -m owner --uid-owner {uid} {loopback_exception}"
        "-j REJECT --reject-with icmp6-adm-prohibited\nCOMMIT\n"
    )


def read_ipv4_nameservers(resolv_conf: Path) -> tuple[str, ...]:
    """Return the IPv4 `nameserver` entries of `resolv_conf`, or () if it is missing.

    Needed because the resolver is not always Docker's 127.0.0.11: under podman
    or the default bridge it is a private address (e.g. 10.89.0.1) that the
    REJECT ranges would otherwise cut off, breaking DNS.
    """
    try:
        content = resolv_conf.read_text()
    except FileNotFoundError:
        return ()

    nameservers: list[str] = []
    for line in content.splitlines():
        fields = line.split()
        if len(fields) < 2 or fields[0] != "nameserver":
            continue
        try:
            address = ipaddress.ip_address(fields[1])
        except ValueError:
            continue
        if address.version == 4:
            nameservers.append(str(address))
    return tuple(nameservers)


def restore(command: str, rules: str) -> None:
    """Feed `rules` to `command` (`iptables-restore` or `ip6tables-restore`).

    Runs a blocking subprocess: callers install their rules once at startup.

    Raises:
        EgressFirewallUnavailableError: The command is missing, or it rejected the
            rules (no CAP_NET_ADMIN, no xt_owner match in the kernel).
    """
    try:
        subprocess.run([command], input=rules, check=True, capture_output=True, text=True)
    except OSError as error:
        raise EgressFirewallUnavailableError(f"{command} could not be run: {error}") from error
    except subprocess.CalledProcessError as error:
        raise EgressFirewallUnavailableError(
            f"{command} exited with {error.returncode}: {error.stderr.strip()}"
        ) from error
