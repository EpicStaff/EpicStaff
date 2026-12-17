import {
    PluginStoreBuildSource,
    PluginStoreFacets,
    PluginStoreInstalled,
    PluginStoreInstalledRelease,
    PluginStoreListing,
    PluginStoreOrganization,
    PluginStorePlugin,
    PluginStoreRelease,
    PluginStoreVersion,
} from '../models/plugin-store.model';

/**
 * What a listing may be given. A `null` version is a plugin with beta versions only, so the version it offers and its
 * channel must be named: they cannot default to the stable version it does not have.
 */
type StoreListingOverrides =
    | (Partial<PluginStoreListing> & { version?: string })
    | (Partial<PluginStoreListing> &
          Pick<PluginStoreListing, 'offered_version' | 'offered_channel'> & { version: null });

/**
 * The Weather sample as the Acme market lists it, a source that offers stable versions only: not on the deployment, so
 * there is nothing to do in the organization.
 */
export function buildStoreListing(overrides: StoreListingOverrides = {}): PluginStoreListing {
    // A source that offers stable versions only offers its highest stable one. A `null` version comes with its own
    // offered version and channel, which the overrides below put in place.
    const version = overrides.version === undefined ? '1.2.0' : overrides.version;
    return {
        source: { id: 4, name: 'Acme market' },
        plugin_identifier: 'weather',
        name: 'Weather',
        summary: 'Forecasts for the places your organization cares about.',
        publisher_name: 'Acme Labs',
        categories: ['productivity'],
        version,
        offered_version: version ?? '',
        offered_channel: 'stable',
        icon_url: '/api/plugin-store/media/aa11/',
        installed: null,
        organization_status: 'unavailable',
        index_expired: false,
        install_blocker: null,
        ...overrides,
    };
}

/** Weather 1.2.0 running on the deployment, installed from the Acme market. */
export function buildStoreInstalled(overrides: Partial<PluginStoreInstalled> = {}): PluginStoreInstalled {
    return { version: '1.2.0', market_source_id: 4, market_source_name: 'Acme market', state: 'running', ...overrides };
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

/** The public repository and signed tag the Acme market built Weather 1.2.0 from. */
export function buildStoreBuildSource(overrides: Partial<PluginStoreBuildSource> = {}): PluginStoreBuildSource {
    return {
        repository: 'https://git.acme.example/weather',
        commit: '0123456789abcdef0123456789abcdef01234567',
        tag: 'v1.2.0',
        tag_signed_by: 'Acme release key',
        visibility: 'public',
        ...overrides,
    };
}

/** What Weather 1.2.0 asks for, as the Acme market lists it. */
export function buildStoreRelease(overrides: Partial<PluginStoreRelease> = {}): PluginStoreRelease {
    return {
        version: '1.2.0',
        channel: 'stable',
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
        build_source: buildStoreBuildSource(),
        build: { by: 'market', declared_source: null },
        deprecated: null,
        revoked: false,
        ...overrides,
    };
}

/** A stable version of Weather in the Acme market's history. */
export function buildStoreVersion(overrides: Partial<PluginStoreVersion> = {}): PluginStoreVersion {
    return {
        version: '1.2.0',
        channel: 'stable',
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
        organization: null,
        ...overrides,
    };
}

/**
 * Weather's page from a source that offers beta versions: 1.3.0-beta.1 is the newest, so Install downloads it, above
 * the stable 1.2.0.
 */
export function buildBetaStorePlugin(overrides: Partial<PluginStorePlugin> = {}): PluginStorePlugin {
    return buildStorePlugin({
        offered_version: '1.3.0-beta.1',
        offered_channel: 'beta',
        installable_version: '1.3.0-beta.1',
        release: buildStoreRelease({ version: '1.3.0-beta.1', channel: 'beta' }),
        versions: [
            buildStoreVersion({ version: '1.3.0-beta.1', channel: 'beta', changelog: '- Radar maps' }),
            buildStoreVersion(),
        ],
        ...overrides,
    });
}

/** Weather 1.2.0 as the deployment runs it: what an organization gets when it adds it. */
export function buildStoreInstalledRelease(
    overrides: Partial<PluginStoreInstalledRelease> = {}
): PluginStoreInstalledRelease {
    return {
        version: '1.2.0',
        user_permissions: [
            {
                action: 'read',
                label: 'View',
                description: 'See the forecasts.',
                defaults: { org_admin: true, member: true, viewer: true },
            },
            {
                action: 'update',
                label: 'Edit',
                description: 'Change the places.',
                defaults: { org_admin: true, member: false, viewer: false },
            },
        ],
        access: [
            {
                resource_type: 'flows',
                resource_label: 'Flows',
                actions: [{ code: 'read', label: 'View' }],
                reason: 'Runs the forecast flow.',
            },
            {
                resource_type: 'secrets',
                resource_label: 'Secrets',
                actions: [{ code: 'update', label: 'Edit' }],
                reason: 'Stores the weather service token.',
            },
        ],
        outbound_hosts: [{ host: 'api.weather.example', reason: 'Fetches the forecasts.' }],
        uses_database: false,
        warnings: [{ code: 'secrets_write', message: 'Can change secrets.' }],
        ...overrides,
    };
}

/** Weather installed from the Acme market and running, not in the organization, which the caller may add it to. */
export function buildStoreOrganization(overrides: Partial<PluginStoreOrganization> = {}): PluginStoreOrganization {
    return {
        plugin_identifier: 'weather',
        status: 'available',
        actions: ['add'],
        add_blocked: null,
        grant: null,
        pending_version: null,
        pending_reason: null,
        revocation: null,
        installed_release: buildStoreInstalledRelease(),
        request: null,
        request_blocked: null,
        ...overrides,
    };
}
