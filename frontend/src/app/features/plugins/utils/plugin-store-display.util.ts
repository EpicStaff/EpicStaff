import { PluginStoreInstalled } from '../models/plugin-store.model';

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
 * the one listed; "Installed from another source" when it did not come from this listing's source (an upload, another
 * source, or a removed one).
 */
export function pluginStoreInstalledLabel(
    sourceId: number,
    listedVersion: string,
    installed: PluginStoreInstalled | null
): string | null {
    if (!installed || installed.state === 'uninstalling') return null;
    if (installed.market_source_id !== sourceId) return 'Installed from another source';
    return installed.version === listedVersion ? 'Installed' : `Installed ${installed.version}`;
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
