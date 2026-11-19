import { PluginAction, PluginState } from './plugin-admin.model';

/**
 * The Store's catalogue (`/api/plugin-store/`): every plugin the market sources list, as their last good sync stored
 * it, for anyone in the organization. The market's text is shown as text; only the fields the market writes in
 * Markdown (a description, a changelog, a data disclosure) go through `renderMarketMarkdown`.
 */

/**
 * Whether the plugin is added to the organization the caller is working in. Nobody sees another organization's. The
 * server answers `null` outside any organization (a SuperAdmin browsing without one).
 */
export type PluginStoreOrganizationStatus = 'added' | 'not_added';

/** The source a listing comes from. Two sources may list the same plugin: a listing is its source and identifier. */
export interface PluginStoreSourceRef {
    id: number;
    name: string;
}

/**
 * The plugin of this identifier on this deployment, whichever way it came: from this source, another one or an upload.
 */
export interface PluginStoreInstalled {
    /** The version it runs. */
    version: string;
    /** The source it was installed from; `null` for an upload, or once that source was removed. */
    market_source_id: number | null;
    /** `uninstalling`: uninstalled, its data kept until it is reinstalled or deleted. */
    state: PluginState;
}

/** A plugin a market source lists, at its highest stable version. */
export interface PluginStoreListing {
    source: PluginStoreSourceRef;
    plugin_identifier: string;
    name: string;
    summary: string;
    publisher_name: string;
    categories: string[];
    version: string;
    /** EpicStaff's own address of the stored icon; `null` while none is stored (the placeholder shows). */
    icon_url: string | null;
    /** `null` while no plugin of this identifier is on the deployment. */
    installed: PluginStoreInstalled | null;
    /** `null` outside any organization. */
    organization_status: PluginStoreOrganizationStatus | null;
    /** The source's last accepted index has expired: the row may be out of date, and installing it is refused. */
    index_expired: boolean;
}

/** What the Store lists: the search and filters, and the page. Empty or `false` filters are not sent. */
export interface PluginStoreQuery {
    /** Name, summary, plugin id or publisher. */
    q: string;
    source: number | null;
    category: string | null;
    /** Installed on this deployment from the listing's source. */
    installed: boolean;
    /** Added to the organization the caller is working in; the server refuses it outside any organization. */
    inMyOrg: boolean;
    page: number;
    pageSize: number;
}

export interface PluginStoreSourceFacet extends PluginStoreSourceRef {
    listing_count: number;
}

export interface PluginStoreCategoryFacet {
    slug: string;
    listing_count: number;
}

/** What the Store can be filtered by. */
export interface PluginStoreFacets {
    sources: PluginStoreSourceFacet[];
    categories: PluginStoreCategoryFacet[];
}

export interface PluginStorePublisher {
    name: string;
    url: string | null;
    git_account: string | null;
}

/** A stored screenshot, at EpicStaff's own address. One that is not stored is left out. */
export interface PluginStoreScreenshot {
    url: string;
    caption: string | null;
}

export interface PluginStoreUserPermission {
    action: PluginAction;
    label: string;
    description: string;
}

export interface PluginStoreAccessAction {
    code: PluginAction;
    label: string;
}

/** Access to EpicStaff a release declares, in plain words. */
export interface PluginStoreAccess {
    resource_type: string;
    resource_label: string;
    actions: PluginStoreAccessAction[];
    reason: string;
}

export interface PluginStoreOutboundHost {
    host: string;
    reason: string;
}

/** What the review of a package would warn about, computed from what the release declares. */
export interface PluginStoreWarning {
    code: string;
    message: string;
}

/** The outcome of the market's automatic checks. */
export interface PluginStoreChecks {
    passed: boolean;
}

/** How the market reviewed a release. */
export interface PluginStoreReview {
    mode: 'automatic' | 'human';
    reviewed_at: string;
}

/** The commit a release was built from. */
export interface PluginStoreBuildSource {
    repository: string;
    commit: string;
    tag: string | null;
    tag_signed_by: string | null;
}

/** Why the source pulled a version back, and what to install instead. */
export interface PluginStoreRevocation {
    reason: string;
    replacement_version: string | null;
}

/**
 * The release the plugin page describes: the highest stable version the source has not revoked, or, when it revoked
 * them all, the highest one (then `revoked`).
 */
export interface PluginStoreRelease {
    version: string;
    released_at: string;
    user_permissions: PluginStoreUserPermission[];
    access: PluginStoreAccess[];
    outbound_hosts: PluginStoreOutboundHost[];
    uses_database: boolean;
    warnings: PluginStoreWarning[];
    checks: PluginStoreChecks | null;
    review: PluginStoreReview | null;
    build_source: PluginStoreBuildSource | null;
    /** Why the market says not to install it any more; `null` while it does not. */
    deprecated: string | null;
    /** The source revoked it: it cannot be installed. */
    revoked: boolean;
}

/** A stable version; beta versions are not shown. */
export interface PluginStoreVersion {
    version: string;
    released_at: string;
    /** Markdown. */
    changelog: string | null;
    /** Why the market says not to install it any more; `null` while it does not. */
    deprecated: string | null;
    revoked: PluginStoreRevocation | null;
}

/** A newer version the plugin's own source offers for the installed plugin (SuperAdmin only). */
export interface PluginStoreUpdate {
    version: string;
    /**
     * The source's plugin list has expired: the update shows, but cannot be downloaded until a sync. The same as the
     * page's `source.index_expired`.
     */
    index_expired: boolean;
}

/** A plugin's page in the Store. */
export interface PluginStorePlugin extends Omit<PluginStoreListing, 'source' | 'index_expired'> {
    source: PluginStoreSourceRef & {
        homepage: string | null;
        /** The source's last accepted index has expired: installs and updates from it are refused until it syncs. */
        index_expired: boolean;
        /** When that index expires or expired; set whenever `index_expired` is. */
        index_expires_at: string | null;
    };
    /** Markdown. */
    description: string | null;
    /** Markdown: what data the plugin sends where. */
    data_disclosure: string | null;
    publisher: PluginStorePublisher;
    tags: string[];
    homepage: string | null;
    support_url: string | null;
    privacy_policy_url: string | null;
    repository: string | null;
    screenshots: PluginStoreScreenshot[];
    synced_at: string;
    /** The highest stable version the source has not revoked; `null` when none is left to install. */
    installable_version: string | null;
    release: PluginStoreRelease;
    /** Newest first. */
    versions: PluginStoreVersion[];
    /** For a SuperAdmin, when the plugin is installed from this source and it offers a newer version; else `null`. */
    update: PluginStoreUpdate | null;
}

/** What an install names: the release, and the plugin and source for the messages around it. */
export interface PluginStoreInstallTarget {
    source: PluginStoreSourceRef;
    plugin_identifier: string;
    name: string;
    version: string;
}
