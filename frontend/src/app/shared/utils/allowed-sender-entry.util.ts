/**
 * The client-side reading of one allowed-sender entry of a webhook trigger (or of another setting with the same rules,
 * see `AllowedSenderEntryRules`): an IPv4 or IPv6 address, optionally with a `/prefix`. It accepts what the backend's
 * `ipaddress.ip_network(entry, strict=False)` accepts, except that it leaves a few rare forms to the backend instead of
 * checking them: an IPv4 netmask after the slash (`10.0.0.0/255.0.0.0`), an IPv6 zone (`fe80::1%eth0`) and, where
 * presets are allowed, any `preset:` entry. Like the backend, it refuses a range that covers every
 * address (prefix length 0); a partly IPv4-mapped IPv6 range that does is left to the backend. It never refuses an
 * entry the backend would store.
 */

const PRESET_PREFIX = 'preset:';
const IPV4_OCTET = /^(0|[1-9]\d{0,2})$/;
const HEXTET = /^[0-9a-f]{1,4}$/i;
const DIGITS = /^\d+$/;
const IPV4_BITS = 32;
const IPV6_BITS = 128;
const IPV6_HEXTETS = 8;
/** The netmask spelling of prefix length 0. */
const IPV4_EMPTY_NETMASK = '0.0.0.0';

/** How a setting with allowed senders differs from the webhook trigger's, which the defaults describe. */
export interface AllowedSenderEntryRules {
    /** The name of the choice that lets every address in, which an entry covering every address points to. */
    anyOptionLabel: string;
    /** Whether a `preset:` entry is left to the backend to check; when false it is refused here. */
    allowsPresets: boolean;
}

/** The webhook trigger's allowed senders: its Any choice and its Telegram preset. */
export const WEBHOOK_SENDER_RULES: AllowedSenderEntryRules = { anyOptionLabel: 'Any sender', allowsPresets: true };

export const INVALID_SENDER_ENTRY_MESSAGE = 'Not an IP address or CIDR range.';
export const EVERY_ADDRESS_SENDER_ENTRY_MESSAGE = everyAddressMessage(WEBHOOK_SENDER_RULES.anyOptionLabel);
/** Said on the later of two same entries. Not an error: the backend keeps one of them. */
export const REPEATED_SENDER_ENTRY_NOTE = 'Already listed above.';

/** Why the entry cannot be an allowed sender, or null when it can (or when only the backend can tell). */
export function allowedSenderEntryError(
    entry: string,
    rules: AllowedSenderEntryRules = WEBHOOK_SENDER_RULES
): string | null {
    const value = entry.trim();
    if (value.toLowerCase().startsWith(PRESET_PREFIX)) return rules.allowsPresets ? null : INVALID_SENDER_ENTRY_MESSAGE;
    const parts = value.split('/');
    if (parts.length > 2) return INVALID_SENDER_ENTRY_MESSAGE;
    const [address, prefix] = parts;
    const everyAddress = everyAddressMessage(rules.anyOptionLabel);
    if (isIpv4Address(address)) {
        if (prefix === undefined) return null;
        if (!isIpv4Prefix(prefix)) return INVALID_SENDER_ENTRY_MESSAGE;
        return isZeroPrefixLength(prefix) || prefix === IPV4_EMPTY_NETMASK ? everyAddress : null;
    }
    if (isIpv6Address(address)) {
        if (prefix === undefined) return null;
        if (!isPrefixLength(prefix, IPV6_BITS)) return INVALID_SENDER_ENTRY_MESSAGE;
        return isZeroPrefixLength(prefix) ? everyAddress : null;
    }
    return INVALID_SENDER_ENTRY_MESSAGE;
}

/** A stored single address (`203.0.113.7/32`, `2001:db8::1/128`) as a user types it; anything else as stored. */
export function displayedSenderEntry(stored: string): string {
    const [address, prefix, ...rest] = stored.split('/');
    if (rest.length) return stored;
    const isIpv6 = address.includes(':');
    if ((prefix === String(IPV4_BITS) && !isIpv6) || (prefix === String(IPV6_BITS) && isIpv6)) return address;
    return stored;
}

/**
 * Whether an entry names the same senders, as written, as one of the entries above it: compared without case and
 * without the full-length prefix of a single address. Other spellings of one network are left to the backend, which
 * merges them.
 */
export function isRepeatedSenderEntry(entry: string, entriesAbove: readonly string[]): boolean {
    const key = senderEntryKey(entry);
    return entriesAbove.some((above) => senderEntryKey(above) === key);
}

/**
 * What makes two entries the same, as written: case is ignored, a single address equals its full-length prefix form,
 * and the Telegram row equals a typed `preset:telegram`.
 */
export function senderEntryKey(entry: string): string {
    return displayedSenderEntry(entry.trim().toLowerCase());
}

function everyAddressMessage(anyOptionLabel: string): string {
    return `Covers every address. Choose ${anyOptionLabel} instead.`;
}

function isIpv4Address(text: string): boolean {
    const octets = text.split('.');
    return octets.length === 4 && octets.every((octet) => IPV4_OCTET.test(octet) && Number(octet) <= 255);
}

// After an IPv4 address the backend also takes a netmask or host mask; whether one is valid is left to it.
function isIpv4Prefix(prefix: string): boolean {
    return isPrefixLength(prefix, IPV4_BITS) || isIpv4Address(prefix);
}

function isPrefixLength(prefix: string, bits: number): boolean {
    return DIGITS.test(prefix) && Number(prefix) <= bits;
}

// The backend reads the digits as a number, so `/00` is prefix length 0 too.
function isZeroPrefixLength(prefix: string): boolean {
    return DIGITS.test(prefix) && Number(prefix) === 0;
}

/**
 * Eight hextets, or fewer with one `::` standing for at least one; the last may be an IPv4 address (two hextets). A
 * zone after `%` is passed on to the backend.
 */
function isIpv6Address(text: string): boolean {
    const [address, ...zone] = text.split('%');
    if (zone.length > 1 || zone[0] === '') return false;
    if (!address.includes(':')) return false;
    const halves = address.split('::');
    if (halves.length > 2) return false;
    const groups = halves.map((half) => (half === '' ? [] : half.split(':')));
    const all = groups.flat();
    let hextetCount = 0;
    for (const [index, group] of all.entries()) {
        if (index === all.length - 1 && group.includes('.')) {
            // An embedded IPv4 address closes the address, never the part before a `::`.
            const isLastHalf = groups.length === 1 || groups[1].length > 0;
            if (!isLastHalf || !isIpv4Address(group)) return false;
            hextetCount += 2;
        } else if (HEXTET.test(group)) {
            hextetCount += 1;
        } else {
            return false;
        }
    }
    return halves.length === 2 ? hextetCount < IPV6_HEXTETS : hextetCount === IPV6_HEXTETS;
}
