import { DatePipe, DOCUMENT } from '@angular/common';
import { HttpErrorResponse, HttpStatusCode } from '@angular/common/http';
import {
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    input,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { Router, RouterLink } from '@angular/router';
import {
    AppSvgIconComponent,
    ButtonComponent,
    ConfirmationDialogService,
    FetchErrorStateComponent,
    LoadingSpinnerComponent,
    TabButtonComponent,
} from '@shared/components';
import { escapeHtml } from '@shared/utils';
import { catchError, EMPTY, expand, filter, finalize, Observable, of, switchMap, take, tap, timer } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { PluginAdminActivityComponent } from '../../components/plugin-admin-activity/plugin-admin-activity.component';
import { PluginBadgeComponent } from '../../components/plugin-badge/plugin-badge.component';
import { PluginDataRemovalsComponent } from '../../components/plugin-data-removals/plugin-data-removals.component';
import { PluginDeprecationNoticeComponent } from '../../components/plugin-deprecation-notice/plugin-deprecation-notice.component';
import { PluginDevelopmentPanelComponent } from '../../components/plugin-development-panel/plugin-development-panel.component';
import { PluginGrantsTableComponent } from '../../components/plugin-grants-table/plugin-grants-table.component';
import { PluginIconComponent } from '../../components/plugin-icon/plugin-icon.component';
import { PluginLifecycleBannerComponent } from '../../components/plugin-lifecycle-banner/plugin-lifecycle-banner.component';
import { PluginLimitsFormComponent } from '../../components/plugin-limits-form/plugin-limits-form.component';
import { PluginReviewDialogResult } from '../../components/plugin-review-dialog/plugin-review-dialog.component';
import { PluginReviewPanelComponent } from '../../components/plugin-review-panel/plugin-review-panel.component';
import { PluginRevocationBannerComponent } from '../../components/plugin-revocation-banner/plugin-revocation-banner.component';
import { PluginRuntimePanelComponent } from '../../components/plugin-runtime-panel/plugin-runtime-panel.component';
import { PluginSettingsFormComponent } from '../../components/plugin-settings-form/plugin-settings-form.component';
import { MARKET_SOURCES_URL, PLUGIN_STORE_URL } from '../../constants/plugin-store.constants';
import {
    PluginDetail,
    PluginLifecycleAction,
    PluginMarketUpdate,
    PluginUpgrade,
    PluginUpgradeStage,
} from '../../models/plugin-admin.model';
import { PluginErrorView } from '../../models/plugin-error.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { PluginStoreApiService } from '../../services/plugin-store-api.service';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import {
    PLUGIN_LIFECYCLE_ACTION_LABELS,
    PLUGIN_STATE_LABELS,
    pluginAutomaticUpdateBlockerLabel,
    pluginLifecycleActionLabel,
    pluginMarketPreReleaseLabel,
    pluginStateTone,
    pluginTrustBadgeTone,
    pluginTrustLabel,
} from '../../utils/plugin-display.util';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';

export type PluginDetailTab =
    | 'overview'
    | 'organizations'
    | 'settings'
    | 'limits'
    | 'runtime'
    | 'development'
    | 'activity';

/** The tabs only a plugin whose current package has a backend has. */
const BACKEND_TABS: readonly PluginDetailTab[] = ['settings', 'limits', 'runtime'];

/** The plugin list's address. */
const PLUGINS_LIST_ROUTE = '/workspace/plugins';

/** How often the page asks again while the plugin is being deleted or upgraded. */
export const PLUGIN_DETAIL_POLL_MS = 5000;

/** A header button. */
interface LifecycleActionButton {
    action: PluginLifecycleAction;
    label: string;
    type: 'outline-primary' | 'outline-danger';
}

/** Why "Review update" waits; `index_expired` comes with a link to the market sources, where the source is synced. */
interface MarketUpdateBlock {
    reason: 'pending_package' | 'upgrade_under_way' | 'index_expired';
    text: string;
}

/**
 * What a source that updates automatically did or will do with the offered version: install it on a coming sync, hold
 * it for review (with what it asks for), or say that it failed.
 */
interface AutomaticUpdateNote {
    tone: 'scheduled' | 'held' | 'failed';
    text: string;
    /** A second sentence; `null` when there is none. */
    detail: string | null;
    /** The labels of what the version asks for that held it; empty unless held. */
    reasons: string[];
}

/** The newer version the plugin's bound market source offers, and whether it can be reviewed now. */
interface MarketUpdateOffer {
    update: PluginMarketUpdate;
    /** "Version" or "Beta version": a beta update says so before it is downloaded. */
    versionLabel: 'Version' | 'Beta version';
    sourceId: number;
    sourceName: string;
    /** `null` when "Review update" can run. */
    block: MarketUpdateBlock | null;
    /** `null` for a source whose updates are manual. */
    automatic: AutomaticUpdateNote | null;
    /**
     * The stable release a SuperAdmin may review by hand beside the offered beta or pre-release: the one in
     * `automatic_stable` when its automatic update was held or failed, or no sync installs it by itself. `null` otherwise.
     */
    stableVersion: string | null;
}

/** How the last, closed upgrade ended; an open stage only in case the server sends one. */
const UPGRADE_OUTCOME_LABELS: Readonly<Record<PluginUpgradeStage, string>> = {
    preparing: 'Preparing',
    maintenance: 'In maintenance',
    migrating: 'Migrating',
    done: 'Upgraded',
    cancelled: 'Cancelled',
    abandoned: 'Abandoned',
};

const LIFECYCLE_ACTION_BUTTON_TYPES: Readonly<Record<PluginLifecycleAction, LifecycleActionButton['type']>> = {
    uninstall: 'outline-danger',
    reinstall: 'outline-primary',
    purge: 'outline-danger',
    retry_removal: 'outline-primary',
    upgrade: 'outline-primary',
    cancel_upgrade: 'outline-danger',
    retry_upgrade: 'outline-primary',
    restore_backup: 'outline-danger',
};

/**
 * `/workspace/plugins/:identifier`: one plugin's approved package, the organizations it is granted to (with the data
 * removals of deleted organizations) and its activity; for a plugin with a backend also its settings, limits and
 * runtime; while the deployment runs in plugin development mode, its Development tab. A plugin installed from a market
 * source names that source in the header, also after the source was removed, when it can no longer be updated.
 *
 * While the market has revoked the version the plugin runs, a warning that cannot be dismissed says so; its actions
 * are the page's own: Review update, the grants table (where the plugin is suspended per organization) and Uninstall
 * when the plugin allows it. While the market deprecates that version, a notice gives the market's message, as text;
 * it is advisory and offers no action. Once the market no longer lists the plugin, the header says that its updates
 * still arrive from the source.
 *
 * When the plugin's own source offers a newer version, a banner names it with "Review update": it downloads that
 * version from the source, as the Store's Install does, and opens its upgrade review; nothing changes until the review
 * is approved. The button waits, saying why, while another version waits for review, while an upgrade is under way
 * (not once it failed) and while the source's index has expired. No other source is ever offered. For a source that
 * updates automatically, the banner also says whether a coming sync installs the version (as the server decides), it
 * needs review (and what it asks for) or it failed to install automatically.
 *
 * The header's buttons are exactly the plugin's `allowed_actions`: "Uninstall…" and "Delete permanently…" open their
 * previews, "Upgrade to <version>…" the pending package's review, "Restore backup…" the Runtime tab's backups;
 * "Reinstall" and "Cancel upgrade" ask for confirmation; "Retry removal" and "Retry" run at once. The banner says what
 * the plugin is going through (uninstalled, being deleted, being upgraded, a restore). While the plugin is being
 * deleted or upgraded, or organizations are still upgrading, the page asks again every few seconds (not while the
 * browser tab is hidden), and says so when a refresh fails. A plugin on screen the server no longer knows was deleted:
 * the page says so and goes back to the list.
 */
@Component({
    selector: 'app-plugin-admin-detail-page',
    imports: [
        AppSvgIconComponent,
        ButtonComponent,
        DatePipe,
        FetchErrorStateComponent,
        LoadingSpinnerComponent,
        PluginAdminActivityComponent,
        PluginBadgeComponent,
        PluginDataRemovalsComponent,
        PluginDeprecationNoticeComponent,
        PluginDevelopmentPanelComponent,
        PluginGrantsTableComponent,
        PluginIconComponent,
        PluginLifecycleBannerComponent,
        PluginLimitsFormComponent,
        PluginReviewPanelComponent,
        PluginRevocationBannerComponent,
        PluginRuntimePanelComponent,
        PluginSettingsFormComponent,
        RouterLink,
        TabButtonComponent,
    ],
    templateUrl: './plugin-admin-detail-page.component.html',
    styleUrl: './plugin-admin-detail-page.component.scss',
})
export class PluginAdminDetailPageComponent {
    /** The route param. */
    readonly identifier = input.required<string>();

    /** The grants table, while the Organizations tab is open. */
    private readonly grantsTable = viewChild('grantsTable', { read: ElementRef<HTMLElement> });

    protected readonly plugin = signal<PluginDetail | null>(null);
    /** The current package has a backend, or the open upgrade gives the plugin its first one. */
    protected readonly hasBackend = computed(() => {
        const plugin = this.plugin();
        return plugin?.current_package?.contents.has_backend === true || plugin?.open_upgrade?.adds_backend === true;
    });
    private readonly selectedTab = signal<PluginDetailTab>('overview');
    /** The deployment runs in plugin development mode: the Development tab is offered. */
    protected readonly hasDevelopmentTab = computed(() => this.plugin()?.development_mode === true);
    /** The selected tab, or Overview when the plugin does not offer it (now). */
    protected readonly tab = computed<PluginDetailTab>(() => {
        const tab = this.selectedTab();
        if (BACKEND_TABS.includes(tab) && !this.hasBackend()) return 'overview';
        if (tab === 'development' && !this.hasDevelopmentTab()) return 'overview';
        return tab;
    });
    protected readonly isLoading = signal(true);
    protected readonly loadError = signal<PluginErrorView | null>(null);
    /** Why the last refresh of a plugin already shown failed; cleared by the next answer. */
    protected readonly pollError = signal<string | null>(null);
    /**
     * Bumped by each "Restore backup…", which opens the Runtime tab and brings its backups into view, again on every
     * click. Picking a tab resets it.
     */
    protected readonly revealBackups = signal(0);
    /**
     * Bumped by each "Suspend in organizations" of the revocation warning, which opens the Organizations tab and brings
     * the grants table into view, again on every click. Picking a tab resets it.
     */
    private readonly revealGrants = signal(0);
    /** A header action is under way; the header's buttons wait. */
    protected readonly isActing = signal(false);
    protected readonly stateLabel = computed(() => {
        const plugin = this.plugin();
        return plugin ? PLUGIN_STATE_LABELS[plugin.state] : '';
    });
    protected readonly stateTone = computed(() => {
        const plugin = this.plugin();
        return plugin ? pluginStateTone(plugin.state) : 'neutral';
    });
    protected readonly trustLabel = computed(() => {
        const plugin = this.plugin();
        return plugin ? pluginTrustLabel(plugin.trust) : '';
    });
    protected readonly trustTone = computed(() => {
        const plugin = this.plugin();
        return plugin ? pluginTrustBadgeTone(plugin.trust) : 'neutral';
    });
    protected readonly canGrant = computed(() => this.plugin()?.state === 'running');
    protected readonly canUninstall = computed(() => this.plugin()?.allowed_actions.includes('uninstall') === true);
    /** The plugin's allowed actions as buttons, in the server's order; an action this page does not know is left out. */
    protected readonly actionButtons = computed<LifecycleActionButton[]>(() => {
        const plugin = this.plugin();
        return (plugin?.allowed_actions ?? []).filter(isKnownLifecycleAction).map((action) => ({
            action,
            label: pluginLifecycleActionLabel(action, plugin?.pending_package ?? null),
            type: LIFECYCLE_ACTION_BUTTON_TYPES[action],
        }));
    });
    /** The update the plugin's bound source offers; `null` without one, and for a plugin whose source was removed. */
    protected readonly marketUpdate = computed(() => marketUpdateOffer(this.plugin()));
    /** The version whose package is downloading from the market; it can take minutes for a large one. */
    protected readonly downloadingVersion = signal<string | null>(null);
    /** An update's package is downloading: every "Review update" waits. */
    protected readonly isDownloadingUpdate = computed(() => this.downloadingVersion() !== null);
    /** Why the last "Review update" was refused; cleared by the next one. */
    protected readonly updateError = signal<PluginErrorView | null>(null);
    /** Read out by the status region while an update downloads. */
    protected readonly updateStatus = computed(() => {
        const offer = this.marketUpdate();
        const version = this.downloadingVersion();
        if (version === null || !offer) return '';
        const label = version === offer.update.version ? offer.versionLabel.toLowerCase() : 'version';
        return `Downloading ${label} ${version} from ${offer.sourceName}…`;
    });
    protected readonly errorTitle = computed(() =>
        this.loadError()?.code === 'plugin_not_found' ? 'Plugin not found' : "Couldn't load the plugin"
    );
    private readonly reloads = signal(0);
    private readonly request = computed(() => ({ identifier: this.identifier(), reload: this.reloads() }));

    private readonly revealGrantsEffect = effect(() => {
        const table = this.grantsTable()?.nativeElement;
        if (!table || this.revealGrants() === 0) return;
        untracked(() => {
            table.scrollIntoView({ block: 'start', behavior: 'smooth' });
            table.focus({ preventScroll: true });
        });
    });

    protected readonly listRoute = PLUGINS_LIST_ROUTE;
    protected readonly marketSourcesRoute = MARKET_SOURCES_URL;
    protected readonly pluginStoreUrl = PLUGIN_STORE_URL;
    protected readonly updateBlockId = 'plugin-update-blocked-reason';

    private readonly storage = inject(PluginsAdminStorageService);
    private readonly dialogs = inject(PluginDialogsService);
    private readonly storeApi = inject(PluginStoreApiService);
    private readonly confirmation = inject(ConfirmationDialogService);
    private readonly toast = inject(ToastService);
    private readonly router = inject(Router);
    private readonly document = inject(DOCUMENT);
    private readonly destroyRef = inject(DestroyRef);
    /** One handler per action, so a new action does not build until it has one. */
    private readonly actionHandlers: Readonly<Record<PluginLifecycleAction, (plugin: PluginDetail) => void>> = {
        uninstall: (plugin) => this.openUninstall(plugin),
        reinstall: (plugin) => this.reinstall(plugin),
        purge: (plugin) => this.openPurge(plugin),
        retry_removal: (plugin) => this.retryRemoval(plugin),
        upgrade: () => this.reviewPending(),
        cancel_upgrade: (plugin) => this.cancelUpgrade(plugin),
        retry_upgrade: (plugin) => this.retryUpgrade(plugin),
        restore_backup: () => this.showBackups(),
    };

    constructor() {
        toObservable(this.request)
            .pipe(
                tap(() => {
                    this.isLoading.set(true);
                    this.loadError.set(null);
                }),
                switchMap(({ identifier }) => {
                    const fetchPlugin = () =>
                        this.storage.getPlugin(identifier).pipe(
                            catchError((error: unknown) => {
                                this.onLoadFailure(identifier, error);
                                return of(null);
                            })
                        );
                    // The next poll, at the first tick the browser tab is shown; it waits for the previous answer.
                    const nextPoll = () =>
                        timer(PLUGIN_DETAIL_POLL_MS, PLUGIN_DETAIL_POLL_MS).pipe(
                            filter(() => !this.document.hidden),
                            take(1),
                            switchMap(fetchPlugin)
                        );
                    return fetchPlugin().pipe(
                        tap(() => this.isLoading.set(false)),
                        // After a failed answer the plugin shown decides, so one failure does not stop the polling.
                        expand((plugin) => (needsPolling(plugin ?? this.plugin()) ? nextPoll() : EMPTY))
                    );
                }),
                takeUntilDestroyed()
            )
            .subscribe((plugin) => {
                if (!plugin) return;
                this.loadError.set(null);
                this.pollError.set(null);
                this.plugin.set(plugin);
            });
    }

    protected selectTab(tab: PluginDetailTab): void {
        this.selectedTab.set(tab);
        this.revealBackups.set(0);
        this.revealGrants.set(0);
    }

    /** The plugin is suspended per organization, in the grants table: it opens the tab and brings the table into view. */
    protected showOrganizations(): void {
        this.selectedTab.set('organizations');
        this.revealGrants.update((count) => count + 1);
    }

    /** "Upgraded", "Cancelled" or "Abandoned". */
    protected upgradeOutcomeLabel(upgrade: PluginUpgrade): string {
        return UPGRADE_OUTCOME_LABELS[upgrade.stage];
    }

    /**
     * Reloads the plugin (its state follows the runtime, its count of active grants the grants) through the same
     * pipeline as the polling, so an older answer never replaces a newer one; a failure keeps what is shown.
     */
    protected refreshPlugin(): void {
        this.reload();
    }

    protected reload(): void {
        this.reloads.update((count) => count + 1);
    }

    protected runAction(action: PluginLifecycleAction): void {
        const plugin = this.plugin();
        if (!plugin || this.isActing()) return;
        this.actionHandlers[action](plugin);
    }

    protected reviewPending(): void {
        const pending = this.plugin()?.pending_package;
        if (!pending) return;
        this.dialogs
            .openReview({ packageId: pending.id })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result) this.afterReview(result);
            });
    }

    /**
     * Downloads the offered version from the plugin's own source and opens its upgrade review, which shows what the
     * version adds. A closed review leaves the package waiting for review, which the page then shows; a refusal says
     * why and shows the plugin as it is now, as the offer may have changed (a revoked version, an expired index).
     */
    /**
     * Downloads `version` from the bound source, as the Store's Install does, and opens its upgrade review: the offered
     * version by default, or the stable release offered beside a beta or a pre-release.
     */
    protected reviewMarketUpdate(version?: string): void {
        const plugin = this.plugin();
        const offer = this.marketUpdate();
        if (!plugin || !offer || offer.block || this.isDownloadingUpdate()) return;
        const reviewed = version ?? offer.update.version;
        if (reviewed !== offer.update.version && reviewed !== offer.stableVersion) return;
        this.downloadingVersion.set(reviewed);
        this.updateError.set(null);
        this.storeApi
            .install({ source_id: offer.sourceId, plugin_identifier: plugin.identifier, version: reviewed })
            .pipe(
                finalize(() => this.downloadingVersion.set(null)),
                switchMap((review) => this.dialogs.openReview({ review })),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (result) => (result ? this.afterReview(result) : this.reload()),
                error: (error: unknown) => {
                    this.updateError.set(toPluginErrorView(error, `Couldn't download version ${reviewed}.`));
                    this.reload();
                },
            });
    }

    private afterReview(result: PluginReviewDialogResult): void {
        if (result.kind === 'approved') {
            this.plugin.set(result.plugin);
            // Restarts the polling, which follows an upgrade the approval started.
            this.reload();
        } else {
            this.reloadOrLeave();
        }
    }

    private openUninstall(plugin: PluginDetail): void {
        this.dialogs
            .openUninstall({ identifier: plugin.identifier, pluginName: plugin.name })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((uninstalled) => {
                if (uninstalled) {
                    this.plugin.set(uninstalled);
                    this.toast.success(`${plugin.name} is uninstalled.`);
                }
                // Also after Cancel: the dialog may have been refused because the plugin moved meanwhile.
                this.reload();
            });
    }

    private reinstall(plugin: PluginDetail): void {
        this.confirmation
            .confirm({
                title: 'Reinstall the plugin?',
                message: `Reinstall ${escapeHtml(plugin.name)}? Organizations it was uninstalled from get it back, with their data.`,
                type: 'warning',
                confirmText: 'Reinstall',
                cancelText: 'Cancel',
            })
            .pipe(
                filter((answer) => answer === true),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() =>
                this.send(
                    this.storage.reinstallPlugin(plugin.identifier),
                    `${plugin.name} is reinstalled.`,
                    "Couldn't reinstall the plugin."
                )
            );
    }

    private openPurge(plugin: PluginDetail): void {
        this.dialogs
            .openPluginPurge({ identifier: plugin.identifier, pluginName: plugin.name })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((deleting) => {
                if (deleting) {
                    this.plugin.set(deleting);
                    this.toast.success(`Deleting ${plugin.name}.`);
                }
                // Restarts loading, and with it the polling of a plugin being deleted.
                this.reload();
            });
    }

    private cancelUpgrade(plugin: PluginDetail): void {
        this.confirmation
            .confirm({
                title: 'Cancel the upgrade?',
                message: escapeHtml(cancelUpgradeText(plugin)),
                type: 'warning',
                confirmText: 'Cancel upgrade',
                cancelText: 'Keep it',
            })
            .pipe(
                filter((answer) => answer === true),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() =>
                this.send(
                    this.storage.cancelUpgrade(plugin.identifier),
                    `The upgrade of ${plugin.name} is cancelled.`,
                    "Couldn't cancel the upgrade."
                )
            );
    }

    private retryUpgrade(plugin: PluginDetail): void {
        this.send(
            this.storage.retryUpgrade(plugin.identifier),
            `The plugin node tries the upgrade of ${plugin.name} again.`,
            "Couldn't retry the upgrade."
        );
    }

    /** The backups live in the Runtime tab; it brings them into view. */
    private showBackups(): void {
        this.selectedTab.set('runtime');
        this.revealBackups.update((count) => count + 1);
    }

    private retryRemoval(plugin: PluginDetail): void {
        this.send(
            this.storage.retryRemoval(plugin.identifier),
            `The plugin node tries again to remove ${plugin.name}.`,
            "Couldn't retry the removal."
        );
    }

    /** Sends a header action with the buttons waiting; then shows the plugin as it is now, and restarts polling. */
    private send(request: Observable<PluginDetail>, successMessage: string, failureFallback: string): void {
        this.isActing.set(true);
        request
            .pipe(
                finalize(() => this.isActing.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (plugin) => {
                    this.plugin.set(plugin);
                    this.toast.success(successMessage);
                    this.reload();
                },
                error: (error: unknown) => {
                    this.toast.error(toPluginErrorView(error, failureFallback).message);
                    // The plugin may have moved meanwhile: show what it is now.
                    this.reload();
                },
            });
    }

    /**
     * A plugin already shown that the server no longer knows was deleted: say so and go back to the list. A plugin it
     * never knew is not found. Another failure keeps a plugin already shown, and says the refresh failed; a first load
     * says why.
     */
    private onLoadFailure(identifier: string, error: unknown): void {
        const shown = this.plugin()?.identifier === identifier ? this.plugin() : null;
        if (isNotFound(error) && shown) {
            this.leaveDeleted(shown);
            return;
        }
        if (shown) {
            this.pollError.set(toPluginErrorView(error, "Couldn't load the plugin.").message);
            return;
        }
        this.plugin.set(null);
        this.loadError.set(toPluginErrorView(error, "Couldn't load the plugin."));
    }

    private leaveDeleted(plugin: PluginDetail): void {
        this.plugin.set(null);
        this.storage.forgetPlugin(plugin.identifier);
        this.toast.success(`${plugin.name} was deleted.`);
        void this.router.navigateByUrl(PLUGINS_LIST_ROUTE);
    }

    /** After a rejection the plugin is gone when it had nothing approved; then the list is the place to be. */
    private reloadOrLeave(): void {
        this.storage
            .getPlugin(this.identifier())
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (plugin) => this.plugin.set(plugin),
                error: (error: unknown) => {
                    if (isNotFound(error)) {
                        void this.router.navigateByUrl(PLUGINS_LIST_ROUTE);
                        return;
                    }
                    this.loadError.set(toPluginErrorView(error, "Couldn't load the plugin."));
                },
            });
    }
}

/** "Cancel the upgrade of Weather to 0.7.0? 0.7.0 is deleted, and Weather goes on with 0.6.0." */
function cancelUpgradeText(plugin: PluginDetail): string {
    const upgrade = plugin.open_upgrade;
    if (!upgrade) return `Cancel the upgrade of ${plugin.name}?`;
    const offline =
        plugin.state === 'maintenance'
            ? ` It starts ${upgrade.from_version} again and is back in a minute or two.`
            : '';
    return (
        `Cancel the upgrade of ${plugin.name} to ${upgrade.to_version}? ${upgrade.to_version} is deleted, and ` +
        `${plugin.name} goes on with ${upgrade.from_version}.${offline}`
    );
}

function marketUpdateOffer(plugin: PluginDetail | null): MarketUpdateOffer | null {
    const update = plugin?.market_update;
    const source = plugin?.market_source;
    if (!plugin || !update || !source || source.id === null) return null;
    const sourceName = source.name ?? source.url;
    return {
        update,
        versionLabel: update.channel === 'beta' ? 'Beta version' : 'Version',
        sourceId: source.id,
        sourceName,
        block: marketUpdateBlock(plugin, update, sourceName),
        automatic: automaticUpdateNote(update),
        stableVersion: stableVersionToReview(update),
    };
}

/**
 * What an automatic source did with the version it installs by itself, or that a coming sync installs it (the server's
 * `will_install_automatically`); `null` for a manual source, and while no sync installs it by itself (an expired
 * index, a package waiting for review, an open upgrade, a plugin not running), when the banner reads as for a manual
 * source. That version is the offered one, unless the offer is a beta or a pre-release, which no automatic update
 * installs: then it is the stable release the server names in `automatic_stable`, and the note names both.
 */
function automaticUpdateNote(update: PluginMarketUpdate): AutomaticUpdateNote | null {
    const stable = update.automatic_stable;
    const facts = stable ?? update;
    // The offered version is the banner's own; a stable one installed instead is named.
    const subject = stable ? stable.version : 'it';
    const attempt = facts.automatic;
    if (attempt?.outcome === 'held') {
        return {
            tone: 'held',
            text:
                attempt.reasons.length > 0
                    ? `Needs review: ${subject} was not installed automatically because of:`
                    : `Needs review: ${subject} was not installed automatically.`,
            detail: null,
            reasons: attempt.reasons.map((reason) => pluginAutomaticUpdateBlockerLabel(reason)),
        };
    }
    if (attempt?.outcome === 'failed') {
        return {
            tone: 'failed',
            text: attempt.message
                ? `Automatic update to ${facts.version} failed: ${attempt.message}`
                : `Automatic update to ${facts.version} failed.`,
            detail: stable
                ? `It is not tried again automatically. Review the update to ${stable.version} to install it yourself.`
                : 'It is not tried again automatically. Review the update to install it yourself.',
            reasons: [],
        };
    }
    if (!facts.will_install_automatically) return null;
    return {
        tone: 'scheduled',
        text: stable
            ? `${stable.version} will install automatically on a coming sync if it asks for nothing new; ` +
              `${pluginMarketPreReleaseLabel(update)} ${update.version} available.`
            : 'Installs automatically on a coming sync if it asks for nothing new.',
        detail: null,
        reasons: [],
    };
}

/**
 * The stable release offered beside a beta or a pre-release that a SuperAdmin reviews by hand: its automatic update was
 * held or failed, or no sync installs it by itself. `null` while a sync installs it, and without one.
 */
function stableVersionToReview(update: PluginMarketUpdate): string | null {
    const stable = update.automatic_stable;
    if (!stable) return null;
    return stable.automatic !== null || !stable.will_install_automatically ? stable.version : null;
}

/** The first reason the update cannot be reviewed now, in the order the SuperAdmin can resolve them. */
function marketUpdateBlock(
    plugin: PluginDetail,
    update: PluginMarketUpdate,
    sourceName: string
): MarketUpdateBlock | null {
    if (plugin.pending_package) {
        return {
            reason: 'pending_package',
            text: `Version ${plugin.pending_package.version} is already waiting for review. Approve or reject it first.`,
        };
    }
    const upgrade = plugin.open_upgrade;
    if (upgrade && !upgrade.failed) {
        return {
            reason: 'upgrade_under_way',
            text: `The upgrade to ${upgrade.to_version} is under way. Review the update once it has finished.`,
        };
    }
    if (update.index_expired) {
        return {
            reason: 'index_expired',
            text: `The plugin list of ${sourceName} has expired, so the update cannot be downloaded until the source syncs a fresh one.`,
        };
    }
    return null;
}

/** The server finishes these on its own: a deletion, an open upgrade (and its restore), organizations upgrading. */
function needsPolling(plugin: PluginDetail | null): boolean {
    if (!plugin) return false;
    return plugin.state === 'purging' || plugin.open_upgrade !== null || plugin.upgrade_hooks.upgrading > 0;
}

function isNotFound(error: unknown): boolean {
    return error instanceof HttpErrorResponse && error.status === HttpStatusCode.NotFound;
}

function isKnownLifecycleAction(action: string): action is PluginLifecycleAction {
    return Object.hasOwn(PLUGIN_LIFECYCLE_ACTION_LABELS, action);
}
