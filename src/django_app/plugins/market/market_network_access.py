"""How EpicStaff may reach one market source: on the public internet only, or on the internal
network, with the source's own CA certificates.

Every fetch for a source (a sync, its images, a package download, a preview or addition) builds
its `MarketFetcher` with the source's `MarketNetworkAccess`, so the address rule and the trusted
certificates always belong to the source being fetched, and no source ever sees another's CAs.
"""

import ssl
from dataclasses import dataclass

import httpx
from epicstaff_plugin.problems import Problem

from plugins.configuration.market_internal_networks import (
    ENABLED_SETTING,
    NETWORKS_SETTING,
    internal_networks_enabled,
    market_internal_networks,
)
from plugins.exceptions import MarketError
from plugins.market.container_networks import container_networks
from plugins.market.market_address_rule import AddressRule
from plugins.market.market_internal_ca import CaCertificatesError, parse_ca_certificates
from plugins.models import MarketFailureCode, MarketSource


@dataclass(frozen=True)
class MarketNetworkAccess:
    """Whether a source is on the internal network, and the CA certificates (PEM) it trusts on
    top of the public roots; certificates only with `internal_network`."""

    internal_network: bool = False
    ca_certificates: str | None = None

    def address_rule(self) -> AddressRule:
        """The addresses this source may be reached at, with the server's settings and this
        container's own networks read now.

        A source marked internal while the switch is off is held to the public rule here too;
        `network_access_for` refuses it before any fetch, so this is the second line only.
        """
        enabled = internal_networks_enabled()
        return AddressRule(
            internal_network=self.internal_network and enabled,
            internal_networks=market_internal_networks(),
            own_networks=container_networks(),
            internal_networks_enabled=enabled,
        )

    def ssl_context(self) -> ssl.SSLContext:
        """The public roots httpx ships, plus the source's own CAs while the server allows the
        internal network; hostname checking on."""
        context = httpx.create_ssl_context(trust_env=False)
        if self.internal_network and self.ca_certificates and internal_networks_enabled():
            context.load_verify_locations(cadata=self.ca_certificates)
        return context


PUBLIC_MARKET_ACCESS = MarketNetworkAccess()


CA_CERTIFICATES_FIELD = "internal_ca_certificates"


def internal_network_disabled() -> MarketError:
    return MarketError(
        MarketFailureCode.INTERNAL_NETWORK_DISABLED,
        "Markets on the internal network are turned off on this server: the server "
        f"administrator must set {ENABLED_SETTING} (and {NETWORKS_SETTING}).",
    )


def _ca_error(code: MarketFailureCode, message: str) -> MarketError:
    return MarketError(code, message, [Problem(CA_CERTIFICATES_FIELD, message)])


def internal_ca_refused() -> MarketError:
    return _ca_error(
        MarketFailureCode.INTERNAL_CA_REFUSED,
        "CA certificates are allowed only for a source on the internal network: set "
        "internal_network to true.",
    )


def checked_ca_certificates(text: str) -> str:
    """`text` as the bundle to store (`parse_ca_certificates`).

    Raises:
        MarketError: `market_internal_ca_invalid`, its one problem at
            `internal_ca_certificates`, saying why.
    """
    try:
        return parse_ca_certificates(text)
    except CaCertificatesError as error:
        raise _ca_error(MarketFailureCode.INTERNAL_CA_INVALID, str(error)) from None


def requested_network_access(
    internal_network: bool, ca_certificates: str | None
) -> MarketNetworkAccess:
    """The access a SuperAdmin asks for a market not added yet (a preview or an addition), its
    CA certificates as given.

    Raises:
        MarketError: `market_internal_ca_refused`: CA certificates without `internal_network`;
            `market_internal_ca_invalid`: they are not a bundle `parse_ca_certificates`
            accepts; `market_internal_network_disabled`: `internal_network` while the server
            switch is off.
    """
    if ca_certificates is not None and not internal_network:
        raise internal_ca_refused()
    checked = None if ca_certificates is None else checked_ca_certificates(ca_certificates)
    if internal_network and not internal_networks_enabled():
        raise internal_network_disabled()
    return MarketNetworkAccess(internal_network, checked)


def network_access_for(source: MarketSource) -> MarketNetworkAccess:
    """The access to fetch `source` with.

    Raises:
        MarketError: `market_internal_network_disabled`: the source is on the internal network
            and the server switch is off now. The source is kept; it syncs, installs and
            updates again once the switch is back on.
    """
    if source.internal_network and not internal_networks_enabled():
        raise internal_network_disabled()
    return MarketNetworkAccess(source.internal_network, source.internal_ca_certificates)
