import {
    PluginStoreInstallBlocker,
    PluginStoreInstallBlockerCode,
    PluginStoreInstalled,
    PluginStoreOrganizationStatus,
} from '../models/plugin-store.model';
import { PluginBadgeTone } from './plugin-display.util';

/** The Store's address query (`q`, `source`, `category`, `installed`, `in_my_org`, `page`), every value a string. */
export type PluginStoreAddressQuery = Record<string, string>;

/** The navigation state key under which the Store hands a plugin's page its query, for the way back. */
export const PLUGIN_STORE_RETURN_QUERY_STATE = 'pluginStoreQuery';

const STORE_QUERY_KEYS: ReadonlySet<string> = new Set(['q', 'source', 'category', 'installed', 'in_my_org', 'page']);

/**
 * The Store query a navigation state carries (see {@link PLUGIN_STORE_RETURN_QUERY_STATE}); `null` when it carries
 * none, or anything but the Store's own keys with string values (history state outlives the page that wrote it).
 */
export function pluginStoreReturnQueryFrom(state: unknown): PluginStoreAddressQuery | null {
    if (typeof state !== 'object' || state === null) return null;
    const query: unknown = (state as Record<string, unknown>)[PLUGIN_STORE_RETURN_QUERY_STATE];
    if (typeof query !== 'object' || query === null) return null;
    const entries = Object.entries(query);
    if (!entries.every(([key, value]) => STORE_QUERY_KEYS.has(key) && typeof value === 'string')) return null;
    return Object.fromEntries(entries) as PluginStoreAddressQuery;
}

/**
 * What a Store listing says about the plugin of its identifier on this deployment; `null` while there is none, or it
 * is uninstalled (its data kept, nothing running). "Installed", or "Installed 1.1.0" when it runs another version than
 * the one listed; "Installed from Beacon market" when it came from another source, "Installed from another source"
 * when it came from an upload or a removed source.
 */
export function pluginStoreInstalledLabel(
    sourceId: number,
    listedVersion: string,
    installed: PluginStoreInstalled | null
): string | null {
    if (!installed || installed.state === 'uninstalling') return null;
    if (installed.market_source_id !== sourceId) {
        return `Installed from ${installed.market_source_name ?? 'another source'}`;
    }
    return installed.version === listedVersion ? 'Installed' : `Installed ${installed.version}`;
}

const ORGANIZATION_STATUS_BADGES: Readonly<
    Record<Exclude<PluginStoreOrganizationStatus, 'unavailable'>, { label: string; tone: PluginBadgeTone }>
> = {
    available: { label: 'Available', tone: 'neutral' },
    added: { label: 'Added', tone: 'success' },
    update_pending: { label: 'Update pending', tone: 'warning' },
    revoked: { label: 'Revoked by market', tone: 'danger' },
    suspended: { label: 'Suspended', tone: 'warning' },
};

/**
 * The badge of the plugin's status in the organization; none outside one, or where nothing can be done
 * (`unavailable`).
 */
export function pluginStoreOrganizationStatusLabel(status: PluginStoreOrganizationStatus | null): string | null {
    return status === null || status === 'unavailable' ? null : ORGANIZATION_STATUS_BADGES[status].label;
}

export function pluginStoreOrganizationStatusTone(status: PluginStoreOrganizationStatus | null): PluginBadgeTone {
    return status === null || status === 'unavailable' ? 'neutral' : ORGANIZATION_STATUS_BADGES[status].tone;
}

/** Why there is only one source per plugin id, after each blocker that comes from it. */
const ONE_SOURCE_RULE = 'A plugin id can be installed from one source only, and updates come only from that source.';

/** Ends each blocker of an installed plugin. */
const SWITCH_SOURCE_HINT = 'To switch, delete it permanently on its page in Plugins first.';

/** Ends each blocker of a package waiting for review. */
const PENDING_REVIEW_HINT = "Approve or reject it on the plugin's page in Plugins first.";

const INSTALL_BLOCKER_TEXTS: Readonly<Record<PluginStoreInstallBlockerCode, (sourceName: string | null) => string>> = {
    installed_from_other_source: (sourceName) =>
        `Installed from ${sourceName ?? 'another source'}. ${ONE_SOURCE_RULE} ${SWITCH_SOURCE_HINT}`,
    installed_from_removed_source: (sourceName) =>
        `Installed from ${sourceName ?? 'a market source that was removed'}. ${ONE_SOURCE_RULE} ${SWITCH_SOURCE_HINT}`,
    installed_from_upload: () => `Installed from an uploaded package. ${ONE_SOURCE_RULE} ${SWITCH_SOURCE_HINT}`,
    review_pending_from_other_source: (sourceName) =>
        `A package from ${sourceName ?? 'another source'} is waiting for review. ` +
        `${ONE_SOURCE_RULE} ${PENDING_REVIEW_HINT}`,
    review_pending_from_upload: () =>
        `An uploaded package is waiting for review. ${ONE_SOURCE_RULE} ${PENDING_REVIEW_HINT}`,
};

/**
 * Why a SuperAdmin cannot install a listing, and what to do about it. The other source is named, or, once it was
 * removed, its address.
 */
export function pluginStoreInstallBlockerText(blocker: PluginStoreInstallBlocker): string {
    return INSTALL_BLOCKER_TEXTS[blocker.code](otherSourceLabel(blocker));
}

const INSTALL_BLOCKER_SHORT_TEXTS: Readonly<
    Record<PluginStoreInstallBlockerCode, (sourceName: string | null) => string>
> = {
    installed_from_other_source: (sourceName) => `Can't install: installed from ${sourceName ?? 'another source'}`,
    installed_from_removed_source: () => "Can't install: installed from a removed source",
    installed_from_upload: () => "Can't install: installed from an upload",
    review_pending_from_other_source: (sourceName) =>
        `Can't install: a package from ${sourceName ?? 'another source'} awaits review`,
    review_pending_from_upload: () => "Can't install: an uploaded package awaits review",
};

/**
 * One short line of why a listing cannot be installed, for a Store card; its Install's tooltip gives the whole of
 * {@link pluginStoreInstallBlockerText}. A removed source is not named by its address here, which is too long for it.
 */
export function pluginStoreInstallBlockerShortText(blocker: PluginStoreInstallBlocker): string {
    return INSTALL_BLOCKER_SHORT_TEXTS[blocker.code](blocker.source?.name ?? null);
}

function otherSourceLabel(blocker: PluginStoreInstallBlocker): string | null {
    if (blocker.source) return blocker.source.name;
    return blocker.source_url ? `the removed source ${blocker.source_url}` : null;
}

/** An address market data names, kept only when it is `https://`; anything else is not shown as a link. */
export function httpsUrlOrNull(url: string | null | undefined): string | null {
    return url?.startsWith('https://') ? url : null;
}

/**
 * An image address from the Store, kept only when it is on EpicStaff's own origin (`origin`), where the server serves
 * the images it downloaded and checked. Anything else would load from elsewhere, so the placeholder shows instead.
 */
export function sameOriginUrlOrNull(url: string | null | undefined, origin: string): string | null {
    if (!url) return null;
    try {
        return new URL(url, origin).origin === origin ? url : null;
    } catch {
        return null;
    }
}
