import { LiveAnnouncer } from '@angular/cdk/a11y';
import { DOCUMENT } from '@angular/common';
import { Component, computed, inject, linkedSignal, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { ActivatedRoute, ParamMap, Router, RouterLink } from '@angular/router';
import {
    ButtonComponent,
    CheckboxComponent,
    LoadingSpinnerComponent,
    PaginationControlsComponent,
    SearchComponent,
    SelectComponent,
    SelectItem,
} from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { catchError, debounceTime, map, of, switchMap, tap } from 'rxjs';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { PluginBadgeComponent } from '../../components/plugin-badge/plugin-badge.component';
import { PluginIconComponent } from '../../components/plugin-icon/plugin-icon.component';
import { PluginStoreInstallActionComponent } from '../../components/plugin-store-install-action/plugin-store-install-action.component';
import { PluginStoreInstallFeedbackComponent } from '../../components/plugin-store-install-feedback/plugin-store-install-feedback.component';
import {
    EXPIRED_LISTING_TOOLTIP,
    MARKET_SOURCES_URL,
    PLUGIN_STORE_QUERY_MAX_LENGTH,
    PLUGIN_STORE_URL,
} from '../../constants/plugin-store.constants';
import { PluginStoreFacets, PluginStoreInstallTarget, PluginStoreListing } from '../../models/plugin-store.model';
import { PluginStoreApiService } from '../../services/plugin-store-api.service';
import { PluginStoreInstallFlowService } from '../../services/plugin-store-install-flow.service';
import { PluginBadgeTone } from '../../utils/plugin-display.util';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';
import {
    PLUGIN_STORE_RETURN_QUERY_STATE,
    PluginStoreAddressQuery,
    pluginStoreInstallBlockerShortText,
    pluginStoreInstalledLabel,
    pluginStoreOrganizationStatusLabel,
    pluginStoreOrganizationStatusTone,
    sameOriginUrlOrNull,
} from '../../utils/plugin-store-display.util';

/** How many listings a Store page shows: the server's default page. */
const PLUGIN_STORE_PAGE_SIZE = 24;

/** How long the search waits after the last keystroke before it asks the server. */
export const PLUGIN_STORE_SEARCH_DEBOUNCE_MS = 300;

/** The search and filters, as the address keeps them (so Back from a plugin's page finds them again). */
interface StoreFilters {
    q: string;
    source: number | null;
    category: string | null;
    installed: boolean;
    inMyOrg: boolean;
}

/** One listing as a card shows it. */
interface StoreCard {
    readonly key: string;
    readonly listing: PluginStoreListing;
    /** The version the card shows and Install downloads: the newest the source offers, a beta one when it offers those. */
    readonly target: PluginStoreInstallTarget;
    readonly isBeta: boolean;
    readonly iconUrl: string | null;
    readonly installedLabel: string | null;
    /** The plugin's status in the organization worked in; `null` outside one, or where nothing can be done. */
    readonly organizationLabel: string | null;
    readonly organizationTone: PluginBadgeTone;
    /**
     * Why Install waits, in one line under it (a SuperAdmin's); its tooltip says it in full. `null` while it can run.
     */
    readonly blockedLine: { id: string; text: string } | null;
    readonly link: (string | number)[];
}

/**
 * `/plugin-store`: every plugin the market sources list, at the newest version each source offers (a beta one, badged,
 * from a source a SuperAdmin let offer beta versions), as their last good sync stored it; a plugin two sources list
 * shows once per source, each card naming its source. Anyone in the organization may browse it, each card saying where
 * the plugin stands in the organization worked in; only a SuperAdmin sees Install (see
 * {@link PluginStoreInstallFlowService}), waiting with the reason on a listing whose plugin id another source or an
 * upload has.
 *
 * Search (name, summary, plugin id, publisher) and the filters (source, category, Installed, and In my organization
 * while working in one) go to the server and into the address, and the page follows the address in turn (a link to a
 * bare `/plugin-store` clears them); a change goes back to the first page. A card opens the plugin's page and hands it
 * the address's query, for its way back. A search or filter change announces how many plugins it found.
 */
@Component({
    selector: 'app-plugin-store-page',
    imports: [
        ButtonComponent,
        CheckboxComponent,
        LoadingSpinnerComponent,
        MatTooltip,
        PaginationControlsComponent,
        PluginBadgeComponent,
        PluginIconComponent,
        PluginStoreInstallActionComponent,
        PluginStoreInstallFeedbackComponent,
        RouterLink,
        SearchComponent,
        SelectComponent,
        TooltipOnOverflowDirective,
    ],
    providers: [PluginStoreInstallFlowService],
    templateUrl: './plugin-store-page.component.html',
    styleUrl: './plugin-store-page.component.scss',
})
export class PluginStorePageComponent {
    // Declared ahead of the state, whose initializers read the address through it.
    private readonly route = inject(ActivatedRoute);
    private readonly initial = filtersFrom(this.route.snapshot.queryParamMap);

    /** What the search field holds; {@link searchQuery} follows it after a pause. */
    protected readonly searchText = signal(this.initial.filters.q);
    protected readonly source = signal<number | null>(this.initial.filters.source);
    protected readonly category = signal<string | null>(this.initial.filters.category);
    protected readonly installedOnly = signal(this.initial.filters.installed);
    protected readonly inMyOrgOnly = signal(this.initial.filters.inMyOrg);
    /**
     * Outside any organization (a SuperAdmin without one) the Store is browsed without one: nothing is "in my
     * organization", so that filter is neither offered nor sent (the server refuses it), and no card says so.
     */
    protected readonly hasOrganization = computed(() => this.activeOrgId() !== null);
    /**
     * The search sent: the field's text, trimmed, once typing pauses. Set at once where waiting would only cost a
     * second request (Clear filters, an address followed).
     */
    private readonly searchQuery = signal(this.initial.filters.q);
    /** Equal values keep one object, so setting a filter to what it was neither loads again nor leaves the page. */
    private readonly filters = computed<StoreFilters>(
        () => ({
            q: this.searchQuery(),
            source: this.source(),
            category: this.category(),
            installed: this.installedOnly(),
            inMyOrg: this.inMyOrgOnly() && this.hasOrganization(),
        }),
        { equal: sameFilters }
    );
    /** The page the address asked for at first; a change of search or filter goes back to the first. */
    protected readonly page = linkedSignal<StoreFilters, number>({
        source: this.filters,
        computation: (_filters, previous) => (previous ? 1 : this.initial.page),
    });
    protected readonly listings = signal<PluginStoreListing[]>([]);
    protected readonly count = signal(0);
    protected readonly isLoading = signal(true);
    protected readonly loadError = signal<string | null>(null);
    protected readonly facets = signal<PluginStoreFacets>({ sources: [], categories: [] });
    protected readonly hasFilters = computed(() => {
        const filters = this.filters();
        return (
            this.searchText().trim() !== '' ||
            filters.source !== null ||
            filters.category !== null ||
            filters.installed ||
            filters.inMyOrg
        );
    });
    protected readonly countLabel = computed(() => `${this.count()} ${this.count() === 1 ? 'plugin' : 'plugins'}`);
    protected readonly sourceItems = computed<SelectItem<number | null>[]>(() => [
        { name: 'All sources', value: null },
        ...this.facets().sources.map((source) => ({
            name: source.name,
            value: source.id,
            tip: String(source.listing_count),
        })),
    ]);
    protected readonly categoryItems = computed<SelectItem<string | null>[]>(() => [
        { name: 'All categories', value: null },
        ...this.facets().categories.map((category) => ({
            name: category.slug,
            value: category.slug,
            tip: String(category.listing_count),
        })),
    ]);
    protected readonly cards = computed<StoreCard[]>(() =>
        this.listings().map((listing) => ({
            key: `${listing.source.id}/${listing.plugin_identifier}`,
            listing,
            target: {
                source: listing.source,
                plugin_identifier: listing.plugin_identifier,
                name: listing.name,
                version: listing.offered_version,
                channel: listing.offered_channel,
            },
            isBeta: listing.offered_channel === 'beta',
            iconUrl: sameOriginUrlOrNull(listing.icon_url, this.origin),
            installedLabel: pluginStoreInstalledLabel(listing.source.id, listing.offered_version, listing.installed),
            organizationLabel: pluginStoreOrganizationStatusLabel(listing.organization_status),
            organizationTone: pluginStoreOrganizationStatusTone(listing.organization_status),
            blockedLine: listing.install_blocker
                ? {
                      id: `store-card-blocked-${listing.source.id}-${listing.plugin_identifier}`,
                      text: pluginStoreInstallBlockerShortText(listing.install_blocker),
                  }
                : null,
            link: [PLUGIN_STORE_URL, listing.source.id, listing.plugin_identifier],
        }))
    );
    /** What the address says about the results shown; handed to a plugin's page for its way back. */
    protected readonly addressQuery = computed(() => addressQueryOf(this.filters(), this.page()));
    protected readonly cardLinkState = computed(() => ({ [PLUGIN_STORE_RETURN_QUERY_STATE]: this.addressQuery() }));
    /** Only a SuperAdmin installs; everyone else browses. */
    protected readonly canInstall = computed(() => this.permissions.isSuperadmin);
    private readonly reloads = signal(0);
    private readonly request = computed(() => ({
        filters: this.filters(),
        page: this.page(),
        // What the badges say depends on the organization worked in, so a switch loads them again.
        organization: this.activeOrgId(),
        reload: this.reloads(),
    }));

    protected readonly pageSize = PLUGIN_STORE_PAGE_SIZE;
    protected readonly marketSourcesUrl = MARKET_SOURCES_URL;
    /** Install waits on a row whose source's listing has expired. */
    protected readonly expiredTooltip = EXPIRED_LISTING_TOOLTIP;
    protected readonly flow = inject(PluginStoreInstallFlowService);

    private readonly permissions = inject(PermissionsService);
    private readonly storeApi = inject(PluginStoreApiService);
    private readonly router = inject(Router);
    private readonly liveAnnouncer = inject(LiveAnnouncer);
    private readonly activeOrgId = inject(ActiveOrgService).activeOrgId;
    private readonly origin = inject(DOCUMENT).location.origin;

    constructor() {
        toObservable(this.searchText)
            .pipe(debounceTime(PLUGIN_STORE_SEARCH_DEBOUNCE_MS), map(normalizedSearch), takeUntilDestroyed())
            .subscribe((query) => this.searchQuery.set(query));

        let previous: { filters: StoreFilters; page: number } | null = null;
        toObservable(this.request)
            .pipe(
                map((request) => {
                    // A search, filter or page change is announced once its results arrive; a reload is not (the
                    // install flow may be announcing a package waiting for review).
                    const isNewSearch =
                        previous !== null && (previous.filters !== request.filters || previous.page !== request.page);
                    previous = { filters: request.filters, page: request.page };
                    return { ...request, isNewSearch };
                }),
                tap(({ filters, page }) => {
                    this.isLoading.set(true);
                    this.loadError.set(null);
                    this.keepInAddress(filters, page);
                }),
                switchMap(({ filters, page, isNewSearch }) =>
                    this.storeApi.list({ ...filters, page, pageSize: PLUGIN_STORE_PAGE_SIZE }).pipe(
                        map((response) => ({ response, isNewSearch })),
                        catchError((error: unknown) => {
                            this.loadError.set(toPluginErrorView(error, "Couldn't load the Plugin store.").message);
                            this.listings.set([]);
                            this.count.set(0);
                            return of(null);
                        })
                    )
                ),
                // Not in the request's own `finalize`: a newer request cancels it after its `tap` above said "loading",
                // and would be shown as finished (and empty) while it still runs.
                tap(() => this.isLoading.set(false)),
                takeUntilDestroyed()
            )
            .subscribe((result) => {
                if (!result) return;
                this.listings.set(result.response.results);
                this.count.set(result.response.count);
                if (result.isNewSearch) void this.liveAnnouncer.announce(this.resultsAnnouncement(), 'polite');
            });

        // The address can change under the page: a link to a bare `/plugin-store` (Browse plugins), or Back and
        // Forward. Its own writes come back equal to what it shows, and change nothing.
        this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((query) => this.followAddress(query));

        // Without the facets the filters offer only "All"; the listings still load.
        this.storeApi
            .facets()
            .pipe(
                catchError(() => of(null)),
                takeUntilDestroyed()
            )
            .subscribe((facets) => {
                if (facets) this.facets.set(facets);
            });
    }

    protected onSourceChange(value: unknown): void {
        this.source.set(typeof value === 'number' ? value : null);
    }

    protected onCategoryChange(value: unknown): void {
        this.category.set(typeof value === 'string' ? value : null);
    }

    /** One request: the search clears at once, not after the pause typing gets. */
    protected clearFilters(): void {
        this.searchText.set('');
        this.searchQuery.set('');
        this.source.set(null);
        this.category.set(null);
        this.installedOnly.set(false);
        this.inMyOrgOnly.set(false);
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
        this.reload();
    }

    protected install(card: StoreCard): void {
        if (card.listing.index_expired) return;
        this.flow.install(card.target, () => this.reload());
    }

    /** Loads the page shown again. */
    private reload(): void {
        this.reloads.update((count) => count + 1);
    }

    private resultsAnnouncement(): string {
        return this.count() === 0 ? 'No plugins match' : `${this.countLabel()} found`;
    }

    /** Replaces the address's query, so a reload, or Back from elsewhere, shows the same results. */
    private keepInAddress(filters: StoreFilters, page: number): void {
        void this.router.navigate([], {
            relativeTo: this.route,
            queryParams: addressQueryOf(filters, page),
            replaceUrl: true,
        });
    }

    /** Shows what an address asks for, unless it is what the page shows already. */
    private followAddress(query: ParamMap): void {
        const asked = filtersFrom(query);
        const askedFilters = { ...asked.filters, inMyOrg: asked.filters.inMyOrg && this.hasOrganization() };
        if (sameQuery(addressQueryOf(askedFilters, asked.page), this.addressQuery())) return;
        this.searchText.set(asked.filters.q);
        this.searchQuery.set(asked.filters.q);
        this.source.set(asked.filters.source);
        this.category.set(asked.filters.category);
        this.installedOnly.set(asked.filters.installed);
        this.inMyOrgOnly.set(asked.filters.inMyOrg);
        // After the filters: a filter change would otherwise send the page back to the first.
        this.page.set(asked.page);
    }
}

/** The search as sent: trimmed, and no longer than the server takes. */
function normalizedSearch(text: string): string {
    return text.trim().slice(0, PLUGIN_STORE_QUERY_MAX_LENGTH);
}

/** The address's query for these results: only what differs from the defaults, every value a string. */
function addressQueryOf(filters: StoreFilters, page: number): PluginStoreAddressQuery {
    const query: PluginStoreAddressQuery = {};
    if (filters.q) query['q'] = filters.q;
    if (filters.source !== null) query['source'] = String(filters.source);
    if (filters.category !== null) query['category'] = filters.category;
    if (filters.installed) query['installed'] = 'true';
    if (filters.inMyOrg) query['in_my_org'] = 'true';
    if (page > 1) query['page'] = String(page);
    return query;
}

function sameQuery(first: PluginStoreAddressQuery, second: PluginStoreAddressQuery): boolean {
    const keys = Object.keys(first);
    return keys.length === Object.keys(second).length && keys.every((key) => first[key] === second[key]);
}

function sameFilters(first: StoreFilters, second: StoreFilters): boolean {
    return (
        first.q === second.q &&
        first.source === second.source &&
        first.category === second.category &&
        first.installed === second.installed &&
        first.inMyOrg === second.inMyOrg
    );
}

/** The search, filters and page an address asks for; anything unreadable is left at its default. */
function filtersFrom(query: ParamMap): { filters: StoreFilters; page: number } {
    const source = Number(query.get('source'));
    const page = Number(query.get('page'));
    return {
        filters: {
            q: normalizedSearch(query.get('q') ?? ''),
            source: Number.isInteger(source) && source > 0 ? source : null,
            category: query.get('category') || null,
            installed: query.get('installed') === 'true',
            inMyOrg: query.get('in_my_org') === 'true',
        },
        page: Number.isInteger(page) && page > 1 ? page : 1,
    };
}
