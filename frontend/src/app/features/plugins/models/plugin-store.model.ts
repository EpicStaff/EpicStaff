import { MarketChannel } from './market.model';
import {
    PluginAction,
    PluginBuildOrigin,
    PluginDeclaredSource,
    PluginGrantState,
    PluginGrantSuspensionCause,
    PluginSourceVisibility,
    PluginState,
} from './plugin-admin.model';

/**
 * The Store's catalogue (`/api/plugin-store/`): every plugin the market sources list, as their last good sync stored
 * it, for anyone in the organization. The market's text is shown as text; only the fields the market writes in
 * Markdown (a description, a changelog, a data disclosure) go through `renderMarketMarkdown`.
 */

/**
 * Where the plugin stands in the organization the caller is working in; nobody sees another organization's. The server
 * answers `null` outside any organization (a SuperAdmin browsing without one).
 *
 * - `unavailable`: nothing to do from this listing: no plugin of this identifier is installed from this listing's
 *   source (it is not installed, or it came from another source or an upload), or it is not running and the
 *   organization has no grant of it.
 * - `available`: installed from this source and running; the organization does not have it.
 * - `added`: the organization has it (`organization.grant.state` tells "being added" and "setup failed" apart).
 * - `update_pending`: it has it, and a newer version is under way or offered by the source.
 * - `revoked`: it has it, and the source revoked the version it runs.
 * - `suspended`: it has it, suspended (by the organization, a SuperAdmin or an uninstall) or its data being deleted.
 */
export type PluginStoreOrganizationStatus =
    | 'unavailable'
    | 'available'
    | 'added'
    | 'update_pending'
    | 'revoked'
    | 'suspended';

/** Why a SuperAdmin cannot install a listing: a plugin id is installed from one source only. */
export type PluginStoreInstallBlockerCode =
    | 'installed_from_other_source'
    | 'installed_from_removed_source'
    | 'installed_from_upload'
    | 'review_pending_from_other_source'
    | 'review_pending_from_upload';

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
    /** That source's name, for everyone; `null` with no source. */
    market_source_name: string | null;
    /** `uninstalling`: uninstalled, its data kept until it is reinstalled or deleted. */
    state: PluginState;
}

/** A plugin a market source lists, at the newest version it offers. */
export interface PluginStoreListing {
    source: PluginStoreSourceRef;
    plugin_identifier: string;
    name: string;
    summary: string;
    publisher_name: string;
    categories: string[];
    /** The highest stable version; `null` for a plugin with beta versions only, from a source that offers those. */
    version: string | null;
    /**
     * The newest version of the channels the source offers: the card shows it, and its Install downloads it. The same
     * as `version` on a source that offers stable versions only.
     */
    offered_version: string;
    offered_channel: MarketChannel;
    /** EpicStaff's own address of the stored icon; `null` while none is stored (the placeholder shows). */
    icon_url: string | null;
    /** `null` while no plugin of this identifier is on the deployment. */
    installed: PluginStoreInstalled | null;
    /** `null` outside any organization; `unavailable` on every listing but the one of the source it is bound to. */
    organization_status: PluginStoreOrganizationStatus | null;
    /** The source's last accepted index has expired: the row may be out of date, and installing it is refused. */
    index_expired: boolean;
    /** Why Install cannot run for this listing; `null` while it can, and always for anyone but a SuperAdmin. */
    install_blocker: PluginStoreInstallBlocker | null;
}

/** What keeps a SuperAdmin from installing a listing, and the other source involved when there is one. */
export interface PluginStoreInstallBlocker {
    code: PluginStoreInstallBlockerCode;
    /**
     * The source the plugin is installed from, or whose package waits for review; `null` for an upload or a removed
     * source.
     */
    source: PluginStoreSourceRef | null;
    /** That source's address, also once it was removed (`source` is then `null`); `null` only for an upload. */
    source_url: string | null;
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

/** Which built-in role gets a permission for people, as the manifest sets it; no organization can change these. */
export interface PluginStoreRoleDefaults {
    org_admin: boolean;
    member: boolean;
    viewer: boolean;
}

export interface PluginStoreInstalledUserPermission extends PluginStoreUserPermission {
    defaults: PluginStoreRoleDefaults;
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
    /** Absent or `null` when the market does not say, as for older markets. */
    visibility?: PluginSourceVisibility | null;
}

/**
 * Who built a release, as the market's signed index says. `declared_source` comes only with `developer`: what the
 * developer says they built it from, which nobody verified, so it is never shown as `build_source`.
 */
export interface PluginStoreBuild {
    by: PluginBuildOrigin;
    declared_source: PluginDeclaredSource | null;
}

/** Why the source pulled a version back, and what to install instead. */
export interface PluginStoreRevocation {
    reason: string;
    replacement_version: string | null;
}

/**
 * The release the plugin page describes, among the channels the source offers: the newest version the source has
 * neither revoked nor deprecated, else the newest it has not revoked, or, when it revoked them all, the newest one (then
 * `revoked`).
 */
export interface PluginStoreRelease {
    version: string;
    channel: MarketChannel;
    released_at: string;
    user_permissions: PluginStoreUserPermission[];
    access: PluginStoreAccess[];
    outbound_hosts: PluginStoreOutboundHost[];
    uses_database: boolean;
    warnings: PluginStoreWarning[];
    checks: PluginStoreChecks | null;
    review: PluginStoreReview | null;
    /** The commit the market built it from; `null` for a release the developer built, or when the market won't say. */
    build_source: PluginStoreBuildSource | null;
    /** `null` when the market does not say, as for older markets and hand-built indexes. */
    build: PluginStoreBuild | null;
    /** Why the market says not to install it any more; `null` while it does not. */
    deprecated: string | null;
    /** The source revoked it: it cannot be installed. */
    revoked: boolean;
}

/** A version of a channel the source offers. */
export interface PluginStoreVersion {
    version: string;
    channel: MarketChannel;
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
    channel: MarketChannel;
    /**
     * The source's plugin list has expired: the update shows, but cannot be downloaded until a sync. The same as the
     * page's `source.index_expired`.
     */
    index_expired: boolean;
}

/** What an organization can do about a plugin, as the server decides it for the caller. */
export type PluginStoreOrganizationAction = 'add' | 'resume' | 'remove' | 'request';

/** Why the caller cannot add the plugin: it declares access their role does not have in the organization. */
export interface PluginStoreAddBlocked {
    code: 'access_exceeds_role';
    /** The resource types (`secrets`) whose declared access goes beyond the caller's role. */
    resource_types: string[];
}

/** The organization's grant of the plugin, as much as its members see of it. */
export interface PluginStoreOrganizationGrant {
    state: PluginGrantState;
    /** Set while the grant is suspended or its data is being deleted. */
    suspension_cause: PluginGrantSuspensionCause | null;
    suspended_at: string | null;
    /** Until when a suspended grant keeps the plugin's data. */
    purge_after: string | null;
}

/** The release the plugin runs on this deployment, which is what the organization gets when it adds it. */
export interface PluginStoreInstalledRelease {
    version: string;
    user_permissions: PluginStoreInstalledUserPermission[];
    access: PluginStoreAccess[];
    outbound_hosts: PluginStoreOutboundHost[];
    uses_database: boolean;
    warnings: PluginStoreWarning[];
}

/**
 * Why `pending_version` is pending: a plugin-wide upgrade, or the organization's step of one, runs (`upgrading`) or
 * failed (`upgrade_failed`); the source offers a newer version its automatic policy installs on a coming sync
 * (`installs_automatically`), or one that waits for a SuperAdmin (`awaiting_superadmin`).
 */
export type PluginStorePendingReason =
    | 'upgrading'
    | 'upgrade_failed'
    | 'installs_automatically'
    | 'awaiting_superadmin';

/** The caller's own last request for the plugin; nobody sees anyone else's. */
export interface PluginStoreOwnRequest {
    requested_at: string;
    /**
     * When the caller may ask again for this plugin: the wait per plugin. The daily limit across plugins is not here.
     */
    next_request_at: string;
    /** `false` when the organization's admins had already been emailed about the plugin that day. */
    notified: boolean;
}

/** Why nobody can request the plugin now. */
export type PluginStoreRequestBlockedCode = 'email_unavailable' | 'no_recipient';

/**
 * The plugin in the organization the caller is working in (`/api/plugins/<identifier>/organization/…`): its status,
 * what the caller may do about it, and what they need to know to do it. Every organization endpoint answers with it,
 * but the removal preview.
 */
export interface PluginStoreOrganization {
    plugin_identifier: string;
    status: PluginStoreOrganizationStatus;
    /**
     * Exactly what the caller may do; the buttons follow this list only. `request` is left out while the caller waits
     * to ask for this plugin again; the daily limit across plugins shows only as a refusal (429).
     */
    actions: PluginStoreOrganizationAction[];
    /** Set when the caller could add it but for the access it declares. */
    add_blocked: PluginStoreAddBlocked | null;
    /** `null` while the organization has no grant of it. */
    grant: PluginStoreOrganizationGrant | null;
    /**
     * The version an upgrade under way moves to, else the newer one its source offers; `null` when none. Independent of
     * `status`: a plugin the organization does not have may have one too.
     */
    pending_version: string | null;
    /** Why `pending_version` is pending; `null` with it. */
    pending_reason: PluginStorePendingReason | null;
    /** Why the source revoked the version the plugin runs; `null` while it has not. */
    revocation: PluginStoreRevocation | null;
    /** `null` while no version of it is approved. */
    installed_release: PluginStoreInstalledRelease | null;
    request: PluginStoreOwnRequest | null;
    /** Set only for a caller who could request it. */
    request_blocked: { code: PluginStoreRequestBlockedCode } | null;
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
    /**
     * What Install downloads, among the channels the source offers: the newest version the source has neither revoked
     * nor deprecated, else the newest it has not revoked; `null` when none is left to install. A deprecated version
     * stays listed in `versions`.
     */
    installable_version: string | null;
    release: PluginStoreRelease;
    /** Newest first. */
    versions: PluginStoreVersion[];
    /** For a SuperAdmin, when the plugin is installed from this source and it offers a newer version; else `null`. */
    update: PluginStoreUpdate | null;
    /**
     * The plugin in the organization worked in; `null` outside any organization, and on a listing of a source the
     * plugin is not installed from.
     */
    organization: PluginStoreOrganization | null;
}

/** What an install names: the release, and the plugin and source for the messages around it. */
export interface PluginStoreInstallTarget {
    source: PluginStoreSourceRef;
    plugin_identifier: string;
    name: string;
    version: string;
    /** Install says so next to its button when it is `beta`; the review reads the package's own `market_channel`. */
    channel: MarketChannel;
}
