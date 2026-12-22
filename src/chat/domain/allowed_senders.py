"""The rules for a desk's bot API senders (`bot_source_mode`, `bot_allowed_source_cidrs`).

The same model as EpicStaff's webhook trigger senders (django_app's
`tables/services/webhook_allowed_senders.py`), without presets: the chat service imports
nothing of Django's, so the rules are kept here in step with that module by hand.
"""

import ipaddress
import re
from typing import NoReturn

from domain.enums import BotSourceMode
from domain.errors import InvalidFieldError

MAX_ALLOWED_SENDER_ENTRIES = 50
ENTRIES_FIELD = "bot_allowed_source_cidrs"
ENTRIES_OUTSIDE_LIST_MODE_REFUSAL = (
    "Allowed senders can only be listed when bot_source_mode is 'list'; send an empty list "
    "with 'any'."
)

# The sender check compares an address inside it as the IPv4 address it maps.
_IPV4_MAPPED_NETWORK = ipaddress.ip_network("::ffff:0:0/96")
# A zone sits between the address and the prefix length: "fe80::1%eth0/64".
_IPV6_ZONE = re.compile(r"%[^/]*")
MAX_QUOTED_ENTRIES = 5

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def allowed_senders_to_store(
    mode: BotSourceMode, entries: list[str] | None, stored_entries: list[str]
) -> list[str]:
    """What `bot_allowed_source_cidrs` stores for `mode`.

    `any` stores an empty list and refuses entries sent with it rather than drop them, so an
    operator never believes a list is in force that is not.

    Args:
        entries: The entries the request sent; None when it sent none, and then a `list` desk
            keeps `stored_entries`.
        stored_entries: The desk's entries now.

    Raises:
        InvalidFieldError: Entries sent with `any`, or (with `list`) an entry that is no IP
            address or range, one that covers every address, none at all or more than
            MAX_ALLOWED_SENDER_ENTRIES once repeats are merged.
    """
    if mode != BotSourceMode.LIST:
        if entries:
            raise InvalidFieldError(ENTRIES_FIELD, ENTRIES_OUTSIDE_LIST_MODE_REFUSAL)
        return []
    return normalize_allowed_senders(stored_entries if entries is None else entries)


def is_allowed_sender(mode: BotSourceMode, entries: list[str], address: str) -> bool:
    """Whether a caller at `address` may call a desk with these allowed senders.

    `entries` are the stored ones (`normalize_allowed_senders`), so an IPv4-mapped caller is
    compared as the IPv4 address it maps, as those entries are. An address that does not parse
    is never on a list.
    """
    if mode != BotSourceMode.LIST:
        return True
    try:
        caller = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(caller, ipaddress.IPv6Address) and caller.ipv4_mapped is not None:
        caller = caller.ipv4_mapped
    return any(caller in ipaddress.ip_network(entry) for entry in entries)


def normalize_allowed_senders(entries: list[str]) -> list[str]:
    """The entries of a `list` desk in their stored form, repeats merged, first one kept.

    An address or range becomes its network in canonical form ("10.1.2.3/8" -> "10.0.0.0/8",
    "2001:DB8::1" -> "2001:db8::1/128", "::ffff:10.0.0.0/104" -> "10.0.0.0/8").

    Raises:
        InvalidFieldError: See `allowed_senders_to_store`.
    """
    # A dict keeps the first occurrence's order and finds repeats in constant time.
    normalized: dict[str, None] = {}
    invalid_entries: list[str] = []
    inexact_mapped_entries: list[str] = []
    every_address_entries: list[str] = []
    for entry in entries:
        # A zone names an interface of the sender's host, not a network: dropped, so the
        # address merges with its plain form.
        value = _IPV6_ZONE.sub("", entry.strip())
        try:
            network = ipaddress.ip_network(value, strict=False)
        except ValueError:
            invalid_entries.append(entry)
            continue
        if _is_partly_ipv4_mapped(network):
            inexact_mapped_entries.append(entry)
            continue
        network = _as_ipv4_if_mapped(network)
        if network.prefixlen == 0:
            every_address_entries.append(entry)
            continue
        normalized[str(network)] = None

    if invalid_entries:
        _refuse(f"Not an IP address or CIDR range: {_quoted(invalid_entries)}.")
    if every_address_entries:
        _refuse(
            f"Range covers every address: {_quoted(every_address_entries)}. To accept every "
            "sender, choose bot_source_mode 'any' instead."
        )
    if inexact_mapped_entries:
        _refuse(
            f"Partly IPv4-mapped IPv6 range: {_quoted(inexact_mapped_entries)}. Senders in "
            "::ffff:0:0/96 are checked as IPv4 addresses; list them as IPv4 ranges."
        )
    if not normalized:
        _refuse("Allowed senders need at least one entry when bot_source_mode is 'list'.")
    if len(normalized) > MAX_ALLOWED_SENDER_ENTRIES:
        _refuse(
            f"Allowed senders take at most {MAX_ALLOWED_SENDER_ENTRIES} entries; "
            f"got {len(normalized)}."
        )
    return list(normalized)


def _refuse(message: str) -> NoReturn:
    raise InvalidFieldError(ENTRIES_FIELD, message)


def _quoted(entries: list[str]) -> str:
    """The first few refused entries, quoted, so a long paste does not flood the message."""
    shown = ", ".join(f"'{entry}'" for entry in entries[:MAX_QUOTED_ENTRIES])
    hidden = len(entries) - MAX_QUOTED_ENTRIES
    return f"{shown} and {hidden} more" if hidden > 0 else shown


def _is_partly_ipv4_mapped(network: IPNetwork) -> bool:
    """Whether the network holds IPv4-mapped addresses and others, so it has no IPv4 form.

    `::/0` is left to the every-address refusal.
    """
    return (
        isinstance(network, ipaddress.IPv6Network)
        and 0 < network.prefixlen < _IPV4_MAPPED_NETWORK.prefixlen
        and network.overlaps(_IPV4_MAPPED_NETWORK)
    )


def _as_ipv4_if_mapped(network: IPNetwork) -> IPNetwork:
    """An IPv4-mapped IPv6 network as the IPv4 network the sender check compares."""
    if not isinstance(network, ipaddress.IPv6Network) or not network.subnet_of(
        _IPV4_MAPPED_NETWORK
    ):
        return network
    return ipaddress.IPv4Network(
        (network.network_address.ipv4_mapped, network.prefixlen - _IPV4_MAPPED_NETWORK.prefixlen)
    )
