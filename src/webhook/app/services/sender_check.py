"""Who sent a webhook request, and whether its trigger accepts that sender.

Outside requests reach this service only through nginx, which names the sender in
X-Real-IP. Any container on the backend network can call the service directly too, and
its X-Real-IP may be forged, so a `list` trigger accepts a request only when its TCP peer
is nginx (the trusted proxy) and then judges the sender nginx reports.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable
from ipaddress import IPv4Address, IPv6Address, ip_address

from fastapi import Request
from loguru import logger
from src.shared.models import WebhookTriggerConfigData

IPAddress = IPv4Address | IPv6Address
HostLookup = Callable[[str], Awaitable[Iterable[str]]]

# Short enough that a removed proxy address stops being trusted within seconds, long
# enough that a burst of requests resolves the name once.
TRUSTED_PROXY_CACHE_SECONDS = 10.0
# A peer that is not a known proxy address resolves the name again at once, in case nginx
# came back with a new address; this bounds how often such peers can cause a lookup.
TRUSTED_PROXY_MIN_LOOKUP_INTERVAL_SECONDS = 1.0
# The lookup runs under a lock every `list` request may wait on, so a slow DNS answer must
# not hold those requests longer than this; a lookup that takes longer counts as failed.
TRUSTED_PROXY_LOOKUP_TIMEOUT_SECONDS = 2.0


def parse_address(value: str | None) -> IPAddress | None:
    """Return the address in `value`, or None when there is none or it is malformed.

    An IPv4-mapped IPv6 address (`::ffff:10.0.0.1`) becomes its IPv4 address, and an
    IPv6 zone (`%eth0`) is dropped, so one host always compares as one address.
    """
    if not value:
        return None
    try:
        address = ip_address(value.strip().split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


async def lookup_host_addresses(host: str) -> list[str]:
    """Return the addresses `host` resolves to. Raises OSError when it does not resolve."""
    address_infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    return [info[4][0] for info in address_infos]


class TrustedProxyResolver:
    """Tells whether a TCP peer is the proxy whose X-Real-IP is believed, by its host name."""

    def __init__(
        self,
        host: str | None,
        lookup: HostLookup = lookup_host_addresses,
        clock: Callable[[], float] = time.monotonic,
        cache_seconds: float = TRUSTED_PROXY_CACHE_SECONDS,
        min_lookup_interval_seconds: float = TRUSTED_PROXY_MIN_LOOKUP_INTERVAL_SECONDS,
        lookup_timeout_seconds: float = TRUSTED_PROXY_LOOKUP_TIMEOUT_SECONDS,
    ):
        """Create a resolver; nothing is resolved until the first `is_trusted_proxy()` call.

        Args:
            host: The proxy's host name, or None to trust no proxy.
            lookup: Resolves a host name to address strings; raises OSError on failure.
        """
        self._host = host
        self._lookup = lookup
        self._clock = clock
        self._cache_seconds = cache_seconds
        self._min_lookup_interval_seconds = min_lookup_interval_seconds
        self._lookup_timeout_seconds = lookup_timeout_seconds
        # None until resolved, and while the name does not resolve.
        self._addresses: frozenset[IPAddress] | None = None
        self._resolved_at: float | None = None
        self._lock = asyncio.Lock()

    @property
    def host(self) -> str | None:
        return self._host

    async def is_trusted_proxy(self, peer: IPAddress) -> bool:
        """Return whether `peer` is one of the proxy's current addresses.

        A cached answer is used for `cache_seconds`. A peer outside the cached addresses
        resolves the name again at once (at most once per `min_lookup_interval_seconds`,
        one lookup for a whole burst), so a recreated nginx with a new address is believed
        on its first request. False when no proxy is configured or the name does not
        resolve within `lookup_timeout_seconds`.
        """
        if self._host is None:
            return False
        if self._is_fresh() and self._addresses is not None and peer in self._addresses:
            return True
        await self._resolve_unless_recent()
        return self._addresses is not None and peer in self._addresses

    def _is_fresh(self) -> bool:
        return (
            self._resolved_at is not None
            and self._clock() - self._resolved_at < self._cache_seconds
        )

    async def _resolve_unless_recent(self) -> None:
        async with self._lock:
            # Requests that waited on the lock use the lookup the first one made.
            if (
                self._resolved_at is not None
                and self._clock() - self._resolved_at < self._min_lookup_interval_seconds
            ):
                return
            previous_lookup_failed = self._resolved_at is not None and self._addresses is None
            try:
                resolved = await asyncio.wait_for(
                    self._lookup(self._host), timeout=self._lookup_timeout_seconds
                )
            except (OSError, TimeoutError) as error:
                # Logged when the name stops resolving, not on every retry while it stays so.
                if not previous_lookup_failed:
                    logger.error(
                        "Trusted proxy host '{}' did not resolve ({}): 'list' webhook "
                        "triggers refuse every request until it does.",
                        self._host,
                        repr(error),
                    )
                self._addresses = None
            else:
                if previous_lookup_failed:
                    logger.info("Trusted proxy host '{}' resolves again.", self._host)
                self._addresses = frozenset(
                    address
                    for address in (parse_address(value) for value in resolved)
                    if address is not None
                )
            self._resolved_at = self._clock()


async def came_through_trusted_proxy(
    request: Request, proxy_resolver: TrustedProxyResolver
) -> bool:
    """Return whether the request's TCP peer is the trusted proxy."""
    peer = parse_address(request.client.host if request.client else None)
    return peer is not None and await proxy_resolver.is_trusted_proxy(peer)


def forwarded_sender(request: Request) -> IPAddress | None:
    """Return the sender the trusted proxy named in X-Real-IP, or None if it is missing or
    malformed. Only meaningful once `came_through_trusted_proxy` is true."""
    return parse_address(request.headers.get("X-Real-IP"))


def is_sender_allowed(config: WebhookTriggerConfigData, sender: IPAddress | None) -> bool:
    """Return whether the trigger accepts the sender. An unknown sender passes only `any`."""
    if config.source_mode == "any":
        return True
    if sender is None:
        return False
    return any(
        sender.version == network.version and sender in network
        for network in config.allowed_source_cidrs
    )


def get_trusted_proxy_resolver(request: Request) -> TrustedProxyResolver:
    """Return the resolver the app created."""
    return request.app.state.trusted_proxy_resolver
