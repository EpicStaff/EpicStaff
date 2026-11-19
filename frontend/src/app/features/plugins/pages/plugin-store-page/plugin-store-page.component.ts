import { LiveAnnouncer } from '@angular/cdk/a11y';
import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { Router, RouterLink } from '@angular/router';
import {
    AppTableCellDirective,
    AppTableColumnDef,
    AppTableComponent,
    ButtonComponent,
    LoadingSpinnerComponent,
    PaginationControlsComponent,
    TableRow,
} from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { catchError, finalize, of, switchMap, tap } from 'rxjs';

import { PluginReviewDialogResult } from '../../components/plugin-review-dialog/plugin-review-dialog.component';
import { PluginStoreInstalled, PluginStoreListing } from '../../models/market.model';
import { PluginErrorCode, PluginErrorView } from '../../models/plugin-error.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { PluginStoreApiService } from '../../services/plugin-store-api.service';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';

/** How many listings a Store page shows. */
const PLUGIN_STORE_PAGE_SIZE = 50;

/** Where an approved install goes, and where a package whose review was closed waits: the plugin's own page. */
const PLUGINS_ROUTE = '/workspace/plugins';

/** Why an Install button waits: the downloads run one at a time. */
const ANOTHER_DOWNLOAD_TOOLTIP = 'Another plugin is downloading';

/** Refusals that mean the Store shows something no longer true, so it loads again to show what is. */
const STALE_LISTING_CODES: ReadonlySet<PluginErrorCode> = new Set<PluginErrorCode>([
    'market_listing_not_found',
    'market_listing_changed',
    'market_source_not_found',
    'plugin_identifier_taken',
    'market_release_revoked',
    'market_index_expired',
]);

const COLUMNS: AppTableColumnDef[] = [
    { key: 'name', label: 'Plugin', width: 'minmax(220px, 3fr)' },
    { key: 'version', label: 'Version', width: 'minmax(90px, 0.8fr)' },
    { key: 'source', label: 'Source', width: 'minmax(140px, 1.5fr)' },
    { key: 'action', label: '', width: 'minmax(140px, 1fr)', align: 'end' },
];

/**
 * `/workspace/plugin-market/store`: every plugin the market sources list, at its highest stable version, as their last
 * good sync stored it; a plugin two sources list shows once per source.
 *
 * Install downloads the listed release and opens its review, the same one an upload opens; one install runs at a time.
 * Approving it opens the plugin's page; rejecting or closing the review loads the Store again. A closed review leaves
 * the package waiting for review, so the page points to the plugin's page, where it can be reviewed without a new
 * download. A plugin already on the deployment shows as installed instead, and says so when it came from elsewhere;
 * an uninstalled one, whose data is kept, links to its page, where it can be reinstalled.
 */
@Component({
    selector: 'app-plugin-store-page',
    imports: [
        AppTableCellDirective,
        AppTableComponent,
        ButtonComponent,
        LoadingSpinnerComponent,
        MatTooltip,
        PaginationControlsComponent,
        RouterLink,
        TooltipOnOverflowDirective,
    ],
    templateUrl: './plugin-store-page.component.html',
    styleUrl: './plugin-store-page.component.scss',
})
export class PluginStorePageComponent {
    protected readonly listings = signal<PluginStoreListing[]>([]);
    protected readonly count = signal(0);
    protected readonly page = signal(1);
    protected readonly isLoading = signal(true);
    protected readonly loadError = signal<string | null>(null);
    /** The listing whose package is downloading; `null` while none is. */
    protected readonly installing = signal<PluginStoreListing | null>(null);
    /** Why the last install was refused; cleared by the next one. */
    protected readonly installError = signal<PluginErrorView | null>(null);
    /** The listing whose package waits for review because its review was closed; cleared by the next install. */
    protected readonly awaitingReview = signal<PluginStoreListing | null>(null);
    protected readonly countLabel = computed(() => `${this.count()} ${this.count() === 1 ? 'plugin' : 'plugins'}`);
    /** Read out by the status region while a package downloads, which can take minutes for a large one. */
    protected readonly installStatus = computed(() => {
        const listing = this.installing();
        return listing ? `Downloading ${listing.name} ${listing.version} from ${listing.source.name}…` : '';
    });
    protected readonly rows = computed<TableRow[]>(() =>
        this.listings().map((listing) => ({ id: listingKey(listing) }))
    );
    private readonly listingsByKey = computed(
        () => new Map(this.listings().map((listing) => [listingKey(listing), listing] as const))
    );
    private readonly reloads = signal(0);
    private readonly request = computed(() => ({ page: this.page(), reload: this.reloads() }));

    protected readonly columns = COLUMNS;
    protected readonly pageSize = PLUGIN_STORE_PAGE_SIZE;
    protected readonly pluginsRoute = PLUGINS_ROUTE;

    private readonly storeApi = inject(PluginStoreApiService);
    private readonly dialogs = inject(PluginDialogsService);
    private readonly router = inject(Router);
    private readonly liveAnnouncer = inject(LiveAnnouncer);
    private readonly destroyRef = inject(DestroyRef);

    constructor() {
        toObservable(this.request)
            .pipe(
                tap(() => {
                    this.isLoading.set(true);
                    this.loadError.set(null);
                }),
                switchMap(({ page }) =>
                    this.storeApi.listListings({ page, pageSize: PLUGIN_STORE_PAGE_SIZE }).pipe(
                        catchError((error: unknown) => {
                            this.loadError.set(toPluginErrorView(error, "Couldn't load the Store.").message);
                            this.listings.set([]);
                            this.count.set(0);
                            return of(null);
                        }),
                        finalize(() => this.isLoading.set(false))
                    )
                ),
                takeUntilDestroyed()
            )
            .subscribe((response) => {
                if (!response) return;
                this.listings.set(response.results);
                this.count.set(response.count);
            });
    }

    protected listingOf(row: TableRow): PluginStoreListing | undefined {
        return this.listingsByKey().get(row['id'] as string);
    }

    protected isInstalling(listing: PluginStoreListing): boolean {
        const installing = this.installing();
        return installing !== null && listingKey(installing) === listingKey(listing);
    }

    /** The button's name: two sources may list the same plugin, so it names the source too. */
    protected installLabel(listing: PluginStoreListing): string {
        return this.isInstalling(listing)
            ? `Downloading ${listing.name}…`
            : `Install ${listing.name} ${listing.version} from ${listing.source.name}`;
    }

    /** The plugin of this identifier the deployment runs, whichever way it came; `null` while it runs none. */
    protected installedOf(listing: PluginStoreListing): PluginStoreInstalled | null {
        return listing.installed?.version ? listing.installed : null;
    }

    /**
     * "Installed", or "Installed 1.1.0" when the deployment runs another version than the one listed; "Installed from
     * another source" when it did not come from this row's source (an upload, another source, or a removed one).
     */
    protected installedLabel(listing: PluginStoreListing, installed: PluginStoreInstalled): string {
        if (installed.market_source_id !== listing.source.id) return 'Installed from another source';
        return installed.version === listing.version ? 'Installed' : `Installed ${installed.version}`;
    }

    /** The plugin is uninstalled with its data kept: its page offers Reinstall, so the Store offers no Install. */
    protected isUninstalled(installed: PluginStoreInstalled): boolean {
        return installed.state === 'uninstalling';
    }

    /** Names the plugin, which the visible "Uninstalled — data kept" leaves out, for the link to its page. */
    protected uninstalledLinkLabel(listing: PluginStoreListing): string {
        return `Uninstalled — data kept: open the page of ${listing.name}`;
    }

    /** Says why the button waits while another listing downloads; else the button's own (none: its label shows). */
    protected installTooltip(listing: PluginStoreListing): string | undefined {
        return this.installing() !== null && !this.isInstalling(listing) ? ANOTHER_DOWNLOAD_TOOLTIP : undefined;
    }

    protected onPageChange(page: number): void {
        this.page.set(page);
    }

    /**
     * Loads again from the first page: a failed load cleared the count, so the page asked for may no longer exist and
     * there is no pagination left to leave it with.
     */
    protected retry(): void {
        this.page.set(1);
        this.reloads.update((count) => count + 1);
    }

    /** "Downloading…" lasts until the package is stored and its review opens; the review then decides what follows. */
    protected install(listing: PluginStoreListing): void {
        if (this.installing()) return;
        this.installing.set(listing);
        this.installError.set(null);
        this.awaitingReview.set(null);
        this.storeApi
            .install({
                source_id: listing.source.id,
                plugin_identifier: listing.plugin_identifier,
                version: listing.version,
            })
            .pipe(
                finalize(() => this.installing.set(null)),
                switchMap((review) => this.dialogs.openReview({ review })),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (result) => this.afterReview(listing, result),
                error: (error: unknown) => {
                    const view = toPluginErrorView(error, `Couldn't install ${listing.name}.`);
                    this.installError.set(view);
                    if (view.code !== null && STALE_LISTING_CODES.has(view.code)) this.reload();
                },
            });
    }

    /**
     * A rejected package is deleted and a closed review leaves it pending; either way the Store may have changed. The
     * pending one is announced too: the focus returns to the Install button, away from the note that appears.
     */
    private afterReview(listing: PluginStoreListing, result: PluginReviewDialogResult | undefined): void {
        if (result?.kind === 'approved') {
            void this.router.navigate([PLUGINS_ROUTE, result.plugin.identifier]);
            return;
        }
        if (!result) {
            this.awaitingReview.set(listing);
            void this.liveAnnouncer.announce(
                `${listing.name} ${listing.version} waits for review on its page in Plugins.`,
                'polite'
            );
        }
        this.reload();
    }

    /** Loads the page shown again. */
    private reload(): void {
        this.reloads.update((count) => count + 1);
    }
}

/** Two sources may list the same plugin, so a listing is its source and identifier together. */
function listingKey(listing: PluginStoreListing): string {
    return `${listing.source.id}/${listing.plugin_identifier}`;
}
