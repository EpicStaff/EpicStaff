"""The rules for a webhook trigger's allowed senders (`source_mode`, `allowed_source_cidrs`).

Shared by the trigger API and the import, so a file cannot store what the API refuses.
The webhook service enforces the result; see `src/webhook/app/services/sender_check.py`.
"""

import ipaddress
import re
from collections.abc import Collection

from loguru import logger
from tables.constants.webhook_source_presets import SOURCE_PRESETS
from tables.models.webhook_models import WebhookSourceMode

MAX_ALLOWED_SENDER_ENTRIES = 50
# The raw list a request or an import file may send, refused by the serializer before any
# entry is parsed, so an oversized list costs nothing. Above MAX_ALLOWED_SENDER_ENTRIES
# so a list with duplicates still gets the clearer "at most 50" message.
MAX_RAW_ALLOWED_SENDER_ENTRIES = 200
MAX_QUOTED_ENTRIES = 5
PRESET_PREFIX = "preset:"

ENTRIES_OUTSIDE_LIST_MODE_REFUSAL = (
    "Allowed senders can only be listed when source_mode is 'list'; send an empty list with 'any'."
)

# Senders inside it are compared as IPv4 addresses by the webhook service.
_IPV4_MAPPED_NETWORK = ipaddress.ip_network("::ffff:0:0/96")
# A zone sits between the address and the prefix length: "fe80::1%eth0/64".
_IPV6_ZONE = re.compile(r"%[^/]*")

IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


class AllowedSendersError(ValueError):
    """The requested allowed senders are refused; the message is shown to the user."""


def normalize_allowed_sender_entries(
    entries: list[str], stored_entries: Collection[str] = ()
) -> list[str]:
    """Return the entries of a `list` mode trigger in their stored form.

    An address or range becomes its network in canonical form ("10.1.2.3/8" ->
    "10.0.0.0/8", "2001:DB8::1" -> "2001:db8::1/128", "::ffff:10.0.0.0/104" ->
    "10.0.0.0/8"); a preset becomes `preset:<lowercase name>`. Duplicates are dropped,
    first occurrence kept.

    Args:
        stored_entries: The trigger's current entries. A preset among them that this
            release no longer knows is kept when sent back, so a trigger saved before the
            preset was removed can still be edited; it allows no sender.

    Raises:
        AllowedSendersError: An entry is neither an IP address/range nor a known preset,
            covers every address, or the result has no entry or more than
            MAX_ALLOWED_SENDER_ENTRIES.
    """
    # A dict keeps the first occurrence's order and finds duplicates in constant time.
    normalized: dict[str, None] = {}
    unknown_presets: list[str] = []
    invalid_entries: list[str] = []
    inexact_mapped_entries: list[str] = []
    every_address_entries: list[str] = []
    for entry in entries:
        value = entry.strip()
        if value.lower().startswith(PRESET_PREFIX):
            preset_name = value[len(PRESET_PREFIX) :].strip().lower()
            value = f"{PRESET_PREFIX}{preset_name}"
            if preset_name not in SOURCE_PRESETS and value not in stored_entries:
                unknown_presets.append(entry)
                continue
        else:
            # The webhook service ignores an IPv6 zone ("fe80::1%eth0") when it matches, so
            # it is dropped here too and the address de-duplicates against its plain form.
            value = _IPV6_ZONE.sub("", value)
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
            value = str(network)
        normalized[value] = None

    if unknown_presets:
        known = ", ".join(f"{PRESET_PREFIX}{name}" for name in sorted(SOURCE_PRESETS))
        raise AllowedSendersError(
            f"Unknown preset: {_quoted(unknown_presets)}. Known presets: {known}."
        )
    if invalid_entries:
        raise AllowedSendersError(f"Not an IP address or CIDR range: {_quoted(invalid_entries)}.")
    if every_address_entries:
        raise AllowedSendersError(
            f"Range covers every address: {_quoted(every_address_entries)}. To accept every "
            "sender, choose source_mode 'any' (Any sender) instead."
        )
    if inexact_mapped_entries:
        raise AllowedSendersError(
            f"Partly IPv4-mapped IPv6 range: {_quoted(inexact_mapped_entries)}. Senders in "
            "::ffff:0:0/96 are checked as IPv4 addresses; list them as IPv4 ranges."
        )
    if not normalized:
        raise AllowedSendersError(
            "Allowed senders need at least one entry when source_mode is 'list'."
        )
    if len(normalized) > MAX_ALLOWED_SENDER_ENTRIES:
        raise AllowedSendersError(
            f"Allowed senders take at most {MAX_ALLOWED_SENDER_ENTRIES} entries; "
            f"got {len(normalized)}."
        )
    return list(normalized)


def allowed_sender_entries_to_store(
    source_mode: str, entries: list[str], stored_entries: Collection[str] = ()
) -> list[str]:
    """Return what `allowed_source_cidrs` stores for `source_mode` and the sent entries.

    `any` stores an empty list and refuses entries rather than drop them, so a user never
    believes a list is in force that is not.

    Args:
        stored_entries: The trigger's current entries; see
            `normalize_allowed_sender_entries`.

    Raises:
        AllowedSendersError: Entries with `any`, or invalid entries with `list`.
    """
    if source_mode != WebhookSourceMode.LIST:
        if entries:
            raise AllowedSendersError(ENTRIES_OUTSIDE_LIST_MODE_REFUSAL)
        return []
    return normalize_allowed_sender_entries(entries, stored_entries)


def published_allowed_senders(
    trigger_id: int, source_mode: str, entries: list[str]
) -> tuple[str, list[str]]:
    """Return the `source_mode` and networks the webhook service is sent for a stored trigger.

    A stored mode other than `any` or `list` (a hand edit, or a value an unreleased build
    saved) is sent as `list` with no networks, so that trigger refuses every sender, and
    is logged. Raising instead would stop the config set that every trigger's config
    travels in.
    """
    if source_mode not in WebhookSourceMode.values:
        logger.error(
            "Webhook trigger {} has unknown stored source_mode {!r}; it refuses every "
            "sender until its allowed senders are saved again.",
            trigger_id,
            source_mode,
        )
        return WebhookSourceMode.LIST.value, []
    return source_mode, expand_allowed_sender_entries(entries)


def expand_allowed_sender_entries(entries: list[str]) -> list[str]:
    """Return the stored entries as plain networks for the webhook service.

    Presets become their current ranges; duplicates are dropped. A preset that no longer
    exists expands to nothing, which only narrows who may send. An entry that is not a
    network in canonical form is skipped and logged rather than raised: the webhook
    service's model refuses it, and one bad row must not stop the config set that every
    trigger's config travels in.
    """
    expanded: dict[str, None] = {}
    for entry in entries:
        if not isinstance(entry, str):
            # ip_network() would read an integer as an address and allow it.
            logger.error("Stored webhook sender entry {!r} is not text; skipped.", entry)
            continue
        if entry.startswith(PRESET_PREFIX):
            preset_name = entry[len(PRESET_PREFIX) :]
            networks = SOURCE_PRESETS.get(preset_name)
            if networks is None:
                logger.warning(
                    "Webhook sender preset '{}' no longer exists; it allows no sender.",
                    preset_name,
                )
                continue
        else:
            networks = [entry]
        for network in networks:
            try:
                expanded[str(ipaddress.ip_network(network))] = None
            except ValueError:
                logger.error(
                    "Stored webhook sender entry {!r} is not a network; it allows no sender.",
                    network,
                )
    return list(expanded)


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
    """Return an IPv4-mapped IPv6 network as the IPv4 network the webhook service compares."""
    if not isinstance(network, ipaddress.IPv6Network) or not network.subnet_of(
        _IPV4_MAPPED_NETWORK
    ):
        return network
    return ipaddress.IPv4Network(
        (network.network_address.ipv4_mapped, network.prefixlen - _IPV4_MAPPED_NETWORK.prefixlen)
    )


def _quoted(entries: list[str]) -> str:
    quoted = ", ".join(f"'{entry}'" for entry in entries[:MAX_QUOTED_ENTRIES])
    remaining = len(entries) - MAX_QUOTED_ENTRIES
    if remaining > 0:
        quoted += f" and {remaining} more"
    return quoted
