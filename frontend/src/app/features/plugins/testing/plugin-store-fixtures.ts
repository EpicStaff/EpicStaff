import {
    PluginStoreFacets,
    PluginStoreInstalled,
    PluginStoreListing,
    PluginStorePlugin,
    PluginStoreRelease,
    PluginStoreVersion,
} from '../models/plugin-store.model';

/** The Weather sample as the Acme market lists it: not on the deployment, not added to the organization. */
export function buildStoreListing(overrides: Partial<PluginStoreListing> = {}): PluginStoreListing {
    return {
        source: { id: 4, name: 'Acme market' },
        plugin_identifier: 'weather',
        name: 'Weather',
        summary: 'Forecasts for the places your organization cares about.',
        publisher_name: 'Acme Labs',
        categories: ['productivity'],
        version: '1.2.0',
        icon_url: '/api/plugin-store/media/aa11/',
        installed: null,
        organization_status: 'not_added',
        index_expired: false,
        ...overrides,
    };
}

/** Weather 1.2.0 running on the deployment, installed from the Acme market. */
export function buildStoreInstalled(overrides: Partial<PluginStoreInstalled> = {}): PluginStoreInstalled {
    return { version: '1.2.0', market_source_id: 4, state: 'running', ...overrides };
}

/** The Acme and Beacon markets, and the categories their plugins are in. */
export function buildStoreFacets(overrides: Partial<PluginStoreFacets> = {}): PluginStoreFacets {
    return {
        sources: [
            { id: 4, name: 'Acme market', listing_count: 12 },
            { id: 5, name: 'Beacon market', listing_count: 3 },
        ],
        categories: [
            { slug: 'productivity', listing_count: 9 },
            { slug: 'weather', listing_count: 2 },
        ],
        ...overrides,
    };
}

/** What Weather 1.2.0 asks for, as the Acme market lists it. */
export function buildStoreRelease(overrides: Partial<PluginStoreRelease> = {}): PluginStoreRelease {
    return {
        version: '1.2.0',
        released_at: '2026-11-01T09:00:00Z',
        user_permissions: [{ action: 'read', label: 'View', description: 'See the forecasts.' }],
        access: [
            {
                resource_type: 'flows',
                resource_label: 'Flows',
                actions: [
                    { code: 'read', label: 'View' },
                    { code: 'use', label: 'Use' },
                ],
                reason: 'Runs the forecast flow.',
            },
        ],
        outbound_hosts: [{ host: 'api.weather.example', reason: 'Fetches the forecasts.' }],
        uses_database: true,
        warnings: [{ code: 'sandbox_code', message: 'Runs code in the sandbox.' }],
        checks: { passed: true },
        review: { mode: 'human', reviewed_at: '2026-11-02T10:00:00Z' },
        build_source: {
            repository: 'https://git.acme.example/weather',
            commit: '0123456789abcdef0123456789abcdef01234567',
            tag: 'v1.2.0',
            tag_signed_by: 'Acme release key',
        },
        deprecated: null,
        revoked: false,
        ...overrides,
    };
}

/** A stable version of Weather in the Acme market's history. */
export function buildStoreVersion(overrides: Partial<PluginStoreVersion> = {}): PluginStoreVersion {
    return {
        version: '1.2.0',
        released_at: '2026-11-01T09:00:00Z',
        changelog: '- Hourly forecasts',
        deprecated: null,
        revoked: null,
        ...overrides,
    };
}

/** Weather's page in the Store, as the Acme market lists it. */
export function buildStorePlugin(overrides: Partial<PluginStorePlugin> = {}): PluginStorePlugin {
    const listing = buildStoreListing();
    return {
        ...listing,
        source: {
            ...listing.source,
            homepage: 'https://acme.example/market',
            index_expired: false,
            index_expires_at: '2026-12-18T08:00:00Z',
        },
        description: 'Forecasts for **every** place you care about.',
        data_disclosure: 'Sends the place names to `api.weather.example`.',
        publisher: { name: 'Acme Labs', url: 'https://acme.example', git_account: 'acme' },
        tags: ['forecast'],
        homepage: 'https://weather.acme.example',
        support_url: 'https://weather.acme.example/support',
        privacy_policy_url: 'https://weather.acme.example/privacy',
        repository: 'https://git.acme.example/weather',
        screenshots: [{ url: '/api/plugin-store/media/bb22/', caption: 'The forecast board' }],
        synced_at: '2026-11-18T08:00:00Z',
        installable_version: '1.2.0',
        release: buildStoreRelease(),
        versions: [buildStoreVersion()],
        update: null,
        ...overrides,
    };
}
