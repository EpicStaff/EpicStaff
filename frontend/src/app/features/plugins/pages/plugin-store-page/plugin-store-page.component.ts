import { Component, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';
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

import { PluginStoreListing } from '../../models/market.model';
import { PluginStoreApiService } from '../../services/plugin-store-api.service';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';

/** How many listings a Store page shows. */
const PLUGIN_STORE_PAGE_SIZE = 50;

const COLUMNS: AppTableColumnDef[] = [
    { key: 'name', label: 'Plugin', width: 'minmax(220px, 3fr)' },
    { key: 'version', label: 'Version', width: 'minmax(90px, 0.8fr)' },
    { key: 'source', label: 'Source', width: 'minmax(140px, 1.5fr)' },
];

/**
 * `/workspace/plugin-market/store`: every plugin the market sources list, at its highest stable version, as their last
 * good sync stored it; a plugin two sources list shows once per source.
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
    protected readonly countLabel = computed(() => `${this.count()} ${this.count() === 1 ? 'plugin' : 'plugins'}`);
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

    private readonly storeApi = inject(PluginStoreApiService);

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
}

/** Two sources may list the same plugin, so a listing is its source and identifier together. */
function listingKey(listing: PluginStoreListing): string {
    return `${listing.source.id}/${listing.plugin_identifier}`;
}
