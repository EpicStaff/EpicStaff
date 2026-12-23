"""Which addresses a market source may be reached at: public ones for a source not on the internal
network; for one on it, only addresses inside the server's list of networks; never Django's own
container networks, loopback, link-local, unspecified, multicast or reserved addresses."""

import ipaddress

import pytest
from plugins.market.market_address_rule import AddressRule

PUBLIC = "93.184.215.14"
INTERNAL = ["10.1.2.3", "172.16.0.1", "172.31.255.254", "192.168.110.80", "100.64.0.1", "fd00::1", "fc00::1", "::ffff:10.0.0.1"]
NEVER = [
    "127.0.0.1",
    "::1",
    "169.254.169.254",
    "fe80::1",
    "0.0.0.0",
    "::",
    "224.0.0.1",
    "ff02::1",
    "240.0.0.1",
    "fec0::1",
    "::ffff:127.0.0.1",
    "::ffff:169.254.169.254",
]
# Django's container on a compose bridge: its subnet and the bridge gateway (the Docker host).
OWN = (ipaddress.ip_network("172.18.0.0/16"), ipaddress.ip_network("172.18.0.1/32"))
CONTAINER_ADDRESSES = ["172.18.0.5", "172.18.0.2", "172.18.0.1", "::ffff:172.18.0.5"]


def _networks(*texts):
    return tuple(ipaddress.ip_network(text) for text in texts)


EVERY_INTERNAL_NETWORK = _networks("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7", f"{PUBLIC}/32")
PUBLIC_ONLY = AddressRule(own_networks=OWN, internal_networks_enabled=True)
INTERNAL_NETWORK = AddressRule(
    internal_network=True, internal_networks=EVERY_INTERNAL_NETWORK, own_networks=OWN, internal_networks_enabled=True
)
OWNER_SETUP = AddressRule(
    internal_network=True, internal_networks=_networks("192.168.110.80/32"), own_networks=OWN, internal_networks_enabled=True
)


def _address(text):
    return ipaddress.ip_address(text)


@pytest.mark.parametrize("address", INTERNAL + NEVER)
def test_a_source_not_on_the_internal_network_reaches_public_addresses_only(address):
    assert PUBLIC_ONLY.allows(_address(PUBLIC))
    assert not PUBLIC_ONLY.allows(_address(address))


@pytest.mark.parametrize("address", [PUBLIC, *[address for address in INTERNAL if not address.startswith("172.")]])
def test_an_internal_network_source_reaches_addresses_inside_the_list(address):
    assert INTERNAL_NETWORK.allows(_address(address))


@pytest.mark.parametrize("address", NEVER)
def test_an_internal_network_source_never_reaches_loopback_link_local_unspecified_multicast_or_reserved(address):
    assert not INTERNAL_NETWORK.allows(_address(address))


@pytest.mark.parametrize("address", CONTAINER_ADDRESSES)
@pytest.mark.parametrize("rule", [PUBLIC_ONLY, INTERNAL_NETWORK], ids=["public", "internal network"])
def test_no_source_reaches_django_s_own_container_network_or_its_gateway_even_inside_the_list(rule, address):
    assert not rule.allows(_address(address))


def test_the_owner_s_market_on_the_docker_host_s_lan_address_is_reached_while_the_bridge_is_refused():
    assert OWNER_SETUP.allows(_address("192.168.110.80"))
    assert not OWNER_SETUP.allows(_address("192.168.110.81"))
    assert not OWNER_SETUP.allows(_address("172.18.0.1"))


@pytest.mark.parametrize(
    ("address", "allowed"),
    [("192.168.110.80", True), ("::ffff:192.168.110.80", True), ("10.1.2.3", False), ("100.64.0.1", False), (PUBLIC, False), ("fd00::1", False)],
)
def test_every_address_must_fall_inside_the_list(address, allowed):
    assert OWNER_SETUP.allows(_address(address)) is allowed


def test_an_empty_list_allows_nothing():
    rule = AddressRule(internal_network=True, own_networks=OWN, internal_networks_enabled=True)

    assert not rule.allows(_address("192.168.1.1"))
    assert not rule.allows(_address(PUBLIC))


@pytest.mark.parametrize("rule", [PUBLIC_ONLY, INTERNAL_NETWORK], ids=["public", "internal network"])
def test_a_refusal_for_the_container_s_own_network_never_names_the_address(rule):
    message = rule.refusal("redis", _address("172.18.0.5"), [_address("172.18.0.5")])

    assert message == "redis resolves to an address on EpicStaff's own network, which EpicStaff never connects to for a market"


def test_an_unmarked_source_on_an_internal_address_is_told_to_mark_it():
    message = PUBLIC_ONLY.refusal("market.internal.example", _address("10.0.0.7"), [_address("10.0.0.7")])

    assert message == (
        "market.internal.example resolves to 10.0.0.7, which is not a public internet address. If this market "
        "is on your internal network, mark the source as such"
    )


def test_with_the_switch_off_the_refusal_names_the_server_setting():
    rule = AddressRule(own_networks=OWN, internal_networks_enabled=False)

    message = rule.refusal("market.internal.example", _address("10.0.0.7"), [_address("10.0.0.7")])

    assert message.endswith(
        "A market on your internal network can be added only once the server administrator enables "
        "PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED"
    )


@pytest.mark.parametrize(
    "addresses", [["127.0.0.1"], ["10.0.0.7", "127.0.0.1"], ["169.254.169.254"], ["10.0.0.7", "172.18.0.5"]]
)
def test_no_remedy_is_suggested_when_marking_the_source_would_not_help(addresses):
    resolved = [_address(address) for address in addresses]

    message = PUBLIC_ONLY.refusal("market.internal.example", resolved[0], resolved)

    assert message == f"market.internal.example resolves to {resolved[0]}, which is not a public internet address"


def test_an_internal_network_source_outside_the_list_is_told_which_setting_limits_it():
    message = OWNER_SETUP.refusal("market.internal.example", _address("10.0.0.7"), [_address("10.0.0.7")])

    assert message == (
        "market.internal.example resolves to 10.0.0.7, which is outside the networks "
        "PLUGINS_MARKET_INTERNAL_NETWORKS allows for markets on the internal network"
    )


def test_an_internal_network_source_on_a_metadata_address_is_told_it_is_never_reached():
    message = INTERNAL_NETWORK.refusal(
        "market.internal.example", _address("169.254.169.254"), [_address("169.254.169.254")]
    )

    assert "which EpicStaff never connects to, even for a market on the internal network" in message
