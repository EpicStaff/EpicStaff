"""Per-uid egress firewall that keeps user code off private networks, and off the internet
when SANDBOX_BLOCK_NETWORK is on.

Ported from the legacy sandbox (src/sandbox/egress_firewall.py). sandbox-worker-network is an
ordinary Docker bridge, so without this an execution can reach the Docker host (on
Docker Desktop even services bound to the host's 127.0.0.1, via host.docker.internal),
the LAN, cloud metadata (169.254.169.254) and every container on sandbox-worker-network. One
worker serves every organization on the instance, which makes that both a host and a
cross-tenant exposure. Dropping `extra_hosts` does not close it: Docker Desktop resolves
host.docker.internal regardless, and on Linux the bridge gateway stays reachable.

The rules match the socket owner's uid (`-m owner --uid-owner`), so only the
dropped-privilege user-code child is filtered: the root worker's own seam traffic to the
manager is unaffected. Private, link-local, shared, reserved and multicast destinations
(plus Azure's host endpoint) are rejected, with carve-outs for DNS and storage. The
manager sits on a private range with no carve-out, so user code cannot reach its API
either. User code keeps plain internet access unless the internet is blocked too: then
everything but the carve-outs is rejected. That is what keeps a storage-enabled
execution off the internet, since its per-execution Landlock rule allows the storage
port on any host and does not cover UDP at all.

Applied once at worker startup via `iptables-restore`. Needs the iptables binary
(Dockerfile.worker), CAP_NET_ADMIN, and a kernel with the xt_owner match. With
SANDBOX_BLOCK_PRIVATE_NETWORK or SANDBOX_BLOCK_NETWORK on, a worker that cannot install
it refuses to start.

The rule builders are shared with the manager's source-build firewall and live in
common/egress_firewall.py; this module decides the worker's carve-outs and installs them.
"""

import socket
from dataclasses import dataclass
from pathlib import Path

from common.egress_firewall import (
    EgressFirewallUnavailableError,
    build_ipv4_rules,
    build_ipv6_rules,
    read_ipv4_nameservers,
    restore,
)
from loguru import logger

from worker import settings

__all__ = [
    "EgressCarveOuts",
    "EgressFirewallUnavailableError",
    "active_carve_outs",
    "apply",
    "is_active",
]

RESOLV_CONF_PATH = Path("/etc/resolv.conf")
# Lists the netns's IPv6 addresses; absent when the kernel has IPv6 disabled,
# in which case there is no IPv6 traffic to filter and ip6tables may not work.
_IF_INET6_PATH = Path("/proc/net/if_inet6")

_CHAIN = "SANDBOX_EGRESS"


@dataclass(frozen=True)
class EgressCarveOuts:
    """Private destinations user code may still reach through the firewall."""

    nameservers: tuple[str, ...]
    storage_endpoints: tuple[tuple[str, int], ...]


_active_carve_outs: EgressCarveOuts | None = None


def is_active() -> bool:
    """Whether `apply()` has installed the firewall in this process."""
    return _active_carve_outs is not None


def active_carve_outs() -> EgressCarveOuts | None:
    """The carve-outs of the installed firewall, or None when it is not installed."""
    return _active_carve_outs


def _resolve_storage_endpoints() -> tuple[tuple[str, int], ...]:
    # NOTE: the storage IP is pinned at startup. If the storage container is
    # recreated with a new IP, user-code storage calls fail closed until the
    # worker restarts; re-resolve per execution if that becomes a problem.
    storage_port = int(settings.STORAGE_PORT)
    try:
        address_infos = socket.getaddrinfo(
            settings.STORAGE_HOST, storage_port, socket.AF_INET, socket.SOCK_STREAM
        )
    except socket.gaierror as error:
        logger.warning(
            "Could not resolve storage host {} for the egress firewall carve-out: {}. "
            "Storage-enabled executions will be unable to reach storage.",
            settings.STORAGE_HOST,
            error,
        )
        return ()
    return tuple(sorted({(info[4][0], storage_port) for info in address_infos}))


def apply(uid: int, *, block_internet: bool) -> None:
    """Install the egress firewall for `uid` and mark it active.

    `block_internet` closes the public internet too, leaving only the carve-outs.

    Runs a blocking subprocess: it is called once from startup, before the
    event loop serves any job, so there is nothing for it to stall.

    Raises:
        EgressFirewallUnavailableError: iptables is missing, the container lacks
            CAP_NET_ADMIN, or the kernel lacks the owner match. The firewall is
            then not marked active.
    """
    global _active_carve_outs

    carve_outs = EgressCarveOuts(
        nameservers=read_ipv4_nameservers(RESOLV_CONF_PATH),
        storage_endpoints=_resolve_storage_endpoints(),
    )
    restore(
        "iptables-restore",
        build_ipv4_rules(
            uid=uid,
            chain=_CHAIN,
            nameservers=carve_outs.nameservers,
            # All of loopback stays open, Docker's embedded DNS included: the worker
            # listens on no port, so loopback holds nothing of root's to protect.
            open_loopback=True,
            allowed_endpoints=carve_outs.storage_endpoints,
            block_internet=block_internet,
        ),
    )
    if _IF_INET6_PATH.exists():
        restore("ip6tables-restore", build_ipv6_rules(uid=uid, allow_loopback=True))
    _active_carve_outs = carve_outs
