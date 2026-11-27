import { PluginUserRef } from './plugin-admin.model';

/**
 * Why a market request or sync failed. The admin market endpoints answer with these codes, and a source's last failed
 * sync stores the same code in `sync.error_code`.
 */
export type MarketFailureCode =
    | 'market_url_refused'
    | 'market_unreachable'
    | 'market_file_too_large'
    | 'market_invalid'
    | 'market_signature_invalid'
    | 'market_key_changed'
    | 'market_source_exists'
    | 'market_source_not_found'
    | 'market_access_denied'
    | 'market_key_unconfirmed'
    | 'market_rolled_back'
    | 'market_protocol_unsupported'
    | 'market_over_limit'
    | 'market_sync_error'
    | 'market_internal_network_disabled'
    | 'market_internal_ca_refused'
    | 'market_internal_ca_invalid';

/** `never_synced` until the first sync; then the result of the last one. */
export type MarketSyncStatus = 'never_synced' | 'ok' | 'failing';

/**
 * What the source's background sync is doing now, apart from how the last one ended: `queued` waits for the worker,
 * `running` is reading the market.
 */
export type MarketSyncActivity = 'idle' | 'queued' | 'running';

/**
 * How plugins installed from the source take its newer versions. `manual`: a SuperAdmin reviews each one.
 * `automatic`: after each sync, a newer version installs by itself when it asks for nothing new (no new access,
 * permissions, settings, database, backend or signer, and no database migrations or upgrade hook); any other waits
 * for review. A change takes effect at the next sync.
 */
export type MarketUpdatePolicy = 'manual' | 'automatic';

/**
 * The channel a version is on, which its SemVer says: a pre-release version (`1.3.0-beta.1`, `1.3.0-rc.2`) is `beta`, a
 * release version `stable`. Beta versions show only from a source a SuperAdmin let offer them (`include_beta`), and are
 * never installed automatically.
 */
export type MarketChannel = 'stable' | 'beta';

/** Whether anyone may read the market, or only a holder of its read token. */
export type MarketAccess = 'public' | 'token';

/**
 * What `market.json` says of a key it lists. `active`: the market's current key; during a rotation it takes over
 * signing once the rotation finishes. `retiring`: the key being replaced; it keeps signing until then.
 */
export type MarketSigningKeyStatus = 'active' | 'retiring';

/**
 * The key a market signs its files with. The key id is random, not derived from the key, so only the fingerprint
 * identifies the key; always show both together.
 */
export interface MarketSigningKey {
    key_id: string;
    /** The minisign public key, sent back unchanged when the source is added. */
    public_key: string;
    /** `SHA256:<unpadded base64>` over the decoded public key. */
    fingerprint: string;
}

/** A key `market.json` lists, with what the market says of it. */
export interface MarketListedKey extends MarketSigningKey {
    status: MarketSigningKeyStatus;
}

/** What a market says about itself, as the preview read it. Nothing is saved by a preview. */
export interface MarketSourcePreview {
    /** The base URL as EpicStaff normalized it; the one to add. */
    url: string;
    name: string;
    description: string | null;
    homepage: string | null;
    contact: string | null;
    access: MarketAccess;
    /** The key that signed `market.json`, the one the source pins when added. */
    signing_key: MarketSigningKey;
    /**
     * Every key `market.json` lists, the signer included. Adding the source pins only the signer; it proposes the
     * others, for the SuperAdmin to confirm one by one.
     */
    signing_keys: MarketListedKey[];
}

/**
 * Whether a market is on the company's internal network, and the CA certificates EpicStaff trusts for it alone. The
 * preview and the addition both send it, so the addition reaches the market exactly as the preview did.
 */
export interface MarketNetworkAccessRequest {
    /** The market may be at a private address. The server refuses it unless its administrator allowed such markets. */
    internal_network: boolean;
    /** PEM text of the CA certificates that sign the market's HTTPS certificate; `null` for none. Only with `internal_network`. */
    internal_ca_certificates: string | null;
}

/** `POST .../plugin-market-sources/preview/`: the address to read and, for a private market, its read token. */
export interface MarketPreviewRequest extends MarketNetworkAccessRequest {
    url: string;
    read_token?: string;
}

/**
 * Adds the previewed market: its URL, the public key the Superadmin confirmed and, for a private market, its read
 * token. The token is stored encrypted and never sent back.
 */
export interface MarketSourceCreateRequest extends MarketNetworkAccessRequest {
    url: string;
    public_key: string;
    read_token?: string;
}

/** A CA certificate a source on the internal network trusts. The server never sends the PEM back. */
export interface MarketCaCertificate {
    /** SHA-256 of the certificate's DER form, in hex. */
    fingerprint_sha256: string;
    /** The subject, in RFC 4514 form (`CN=Acme Root CA,O=Acme`). */
    subject: string;
    expires_at: string;
}

/** A key the source trusts; every market file must verify with one of them. */
export interface MarketPinnedKey {
    key_id: string;
    fingerprint: string;
    pinned_at: string;
    /** What the market's last accepted `market.json` says of the key; `null` while it no longer lists it. */
    market_status: MarketSigningKeyStatus | null;
}

/**
 * A key the market lists that the source does not trust yet. EpicStaff never verifies anything with it until a
 * SuperAdmin confirms it, which they should do only when the market's operator gave them its fingerprint through
 * another channel: the endorsement is only the old key's signature.
 */
export interface MarketProposedKey {
    key_id: string;
    /** The minisign public key, sent back unchanged to confirm it. */
    public_key: string;
    fingerprint: string;
    proposed_at: string;
    /** The pinned key that signed the `market.json` listing it. */
    endorsed_by_key_id: string | null;
}

/**
 * Whether the source has a read token. The token itself is write-only: the server never sends it back, only its last
 * 4 characters and when it was set.
 */
export interface MarketSourceReadToken {
    configured: boolean;
    /** The last 4 characters while `configured`. */
    tail: string | null;
    set_at: string | null;
}

/** One reason an index entry was left out: where in the index (never empty), and what is wrong there. */
export interface MarketSkippedEntryProblem {
    loc: string;
    message: string;
}

/**
 * An index entry a sync left out instead of failing: it needs a newer EpicStaff, or it is invalid. The text comes
 * from the market and the server; show it as text, never as markup.
 */
export interface MarketSkippedEntry {
    /** `null` when the entry had no readable plugin id. */
    plugin_id: string | null;
    /** `null` for a whole plugin, or when the version was unreadable. What was left out is `whole_plugin`'s to say. */
    version: string | null;
    /** `true`: the whole plugin was left out. `false`: one version was left out; the plugin is still listed. */
    whole_plugin: boolean;
    /** At most 10 per entry, then one `and <n> more` problem counting the rest. */
    problems: MarketSkippedEntryProblem[];
}

/** The outcome of the source's syncs; a failure keeps the last good listings. */
export interface MarketSourceSync {
    status: MarketSyncStatus;
    last_attempt_at: string | null;
    last_success_at: string | null;
    /** Set while `status` is `failing`. */
    error_code: MarketFailureCode | null;
    error_message: string | null;
    /** The `sequence` of the last accepted index; set when the source is added (the baseline), before the first sync. */
    index_sequence: number | null;
    /** How many index entries the last successful sync left out. A failed sync does not change it. */
    skipped_entry_count: number;
    /** Up to the first 50 of them, for display; `skipped_entry_count` can be higher. */
    skipped_entries: MarketSkippedEntry[];
    /** Whether a sync is queued or running now; `status` keeps the outcome of the last one meanwhile. */
    activity: MarketSyncActivity;
    /** When the schedule syncs the source next; `null` while it is due now. */
    next_scheduled_at: string | null;
    /** The scheduled sync is well past due: the scheduler may not be running. */
    overdue: boolean;
    /**
     * The last accepted index has expired: its plugins stay listed, but installs and updates from the source are
     * refused until a sync brings a current one.
     */
    stale: boolean;
    /** When the last accepted index expires; `null` before the first one. */
    index_expires_at: string | null;
}

/** A market the deployment reads plugins from. */
export interface MarketSource {
    id: number;
    url: string;
    name: string;
    description: string | null;
    homepage: string | null;
    /** What the last accepted `market.json` says: `token` when only a holder of a read token may read the market. */
    access: MarketAccess;
    read_token: MarketSourceReadToken;
    pinned_keys: MarketPinnedKey[];
    /** Keys the market lists that wait for a SuperAdmin's confirmation, oldest first. */
    proposed_keys: MarketProposedKey[];
    sync: MarketSourceSync;
    /** How many plugins the last good sync listed. */
    listing_count: number;
    created_at: string;
    created_by: PluginUserRef | null;
    update_policy: MarketUpdatePolicy;
    /**
     * The Store offers the source's beta versions too (pre-release versions, `1.3.0-beta.1`): it lists them, an install
     * may pick one, and the update offer considers them. Automatic updates install only stable versions all the same.
     * Turning it off changes nothing installed: a beta keeps running, and a later stable version is offered as its
     * update.
     */
    include_beta: boolean;
    /** The market is on the company's internal network: EpicStaff may reach it at a private address. */
    internal_network: boolean;
    /** The source's own CA certificates; empty without any. Only a source on the internal network has them. */
    internal_ca_certificates: MarketCaCertificate[];
}

/**
 * What `PATCH .../plugin-market-sources/<id>/` changes; each field is optional. A change of `internal_network` or
 * `internal_ca_certificates` queues a sync. `internal_network: false` removes the CA certificates too;
 * `internal_ca_certificates: null` removes them alone.
 */
export interface MarketSourceUpdateRequest {
    update_policy?: MarketUpdatePolicy;
    include_beta?: boolean;
    internal_network?: boolean;
    internal_ca_certificates?: string | null;
}

/** `PUT .../plugin-market-sources/<id>/read-token/`: the new token, which replaces any the source had. */
export interface MarketReadTokenRequest {
    read_token: string;
}

/** `POST .../plugin-market-sources/<id>/keys/confirm/`: the full public key of the proposed key, as it was shown. */
export interface MarketKeyConfirmRequest {
    public_key: string;
}

/** Downloads a listed release and opens its review: the fields the Store shows identify it. */
export interface PluginStoreInstallRequest {
    source_id: number;
    plugin_identifier: string;
    version: string;
}
