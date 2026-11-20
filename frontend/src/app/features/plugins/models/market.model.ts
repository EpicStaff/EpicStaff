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
    | 'market_private_unsupported'
    | 'market_rolled_back'
    | 'market_protocol_unsupported'
    | 'market_over_limit'
    | 'market_sync_error';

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

/** Whether anyone may read the market, or only a holder of its read token. */
export type MarketAccess = 'public' | 'token';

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
}

/** Adds the previewed market: its URL and the public key the Superadmin confirmed. */
export interface MarketSourceCreateRequest {
    url: string;
    public_key: string;
}

/** A key the source trusts; every market file must verify with one of them. */
export interface MarketPinnedKey {
    key_id: string;
    fingerprint: string;
    pinned_at: string;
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
    pinned_keys: MarketPinnedKey[];
    sync: MarketSourceSync;
    /** How many plugins the last good sync listed. */
    listing_count: number;
    created_at: string;
    created_by: PluginUserRef | null;
    update_policy: MarketUpdatePolicy;
}

/** What `PATCH .../plugin-market-sources/<id>/` changes. */
export interface MarketSourceUpdateRequest {
    update_policy: MarketUpdatePolicy;
}

/** Downloads a listed release and opens its review: the fields the Store shows identify it. */
export interface PluginStoreInstallRequest {
    source_id: number;
    plugin_identifier: string;
    version: string;
}
