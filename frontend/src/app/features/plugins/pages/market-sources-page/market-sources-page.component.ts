import { DatePipe } from '@angular/common';
import { Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import {
    AppTableCellDirective,
    AppTableColumnDef,
    AppTableComponent,
    ButtonComponent,
    ConfirmationDialogService,
    LoadingSpinnerComponent,
    TableRow,
} from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { escapeHtml, getRelativeTime } from '@shared/utils';
import { filter, finalize, switchMap } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { MarketSkippedEntriesComponent } from '../../components/market-skipped-entries/market-skipped-entries.component';
import { PluginBadgeComponent } from '../../components/plugin-badge/plugin-badge.component';
import { MarketSkippedEntry, MarketSource, MarketSourceSync, MarketSyncStatus } from '../../models/market.model';
import { MarketSourcesApiService } from '../../services/market-sources-api.service';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { PluginBadgeTone } from '../../utils/plugin-display.util';
import { pluginErrorMessage, toPluginErrorView } from '../../utils/plugin-error-message.util';

const SYNC_STATUS_LABELS: Readonly<Record<MarketSyncStatus, string>> = {
    never_synced: 'Never synced',
    ok: 'OK',
    failing: 'Failing',
};

const SYNC_STATUS_TONES: Readonly<Record<MarketSyncStatus, PluginBadgeTone>> = {
    never_synced: 'neutral',
    ok: 'success',
    failing: 'danger',
};

const COLUMNS: AppTableColumnDef[] = [
    { key: 'market', label: 'Market', width: 'minmax(220px, 2fr)' },
    { key: 'status', label: 'Status', width: 'minmax(220px, 2fr)' },
    { key: 'lastSync', label: 'Last sync', width: 'minmax(140px, 1fr)' },
    { key: 'listings', label: 'Plugins', width: 'minmax(80px, 0.6fr)' },
    { key: 'actions', label: 'Actions', width: 'minmax(190px, 1.2fr)', align: 'end' },
];

/** One source as a row shows it. */
interface SourceEntry {
    id: number;
    name: string;
    url: string;
    statusLabel: string;
    statusTone: PluginBadgeTone;
    /** Why the last sync failed, while the source is failing. */
    failure: string | null;
    lastAttemptAt: string | null;
    lastAttempt: string | null;
    /** When the last good sync was, shown while the source is failing. */
    lastSuccess: string | null;
    listingCount: number;
    /** What the last good sync left out of the index; still true while the source is failing. */
    skippedEntryCount: number;
    skippedEntries: MarketSkippedEntry[];
}

/**
 * `/workspace/plugin-market/sources`: the markets the deployment reads plugins from, how their last sync went, and
 * Add source, Sync now and Remove. SuperAdmin only.
 */
@Component({
    selector: 'app-market-sources-page',
    imports: [
        AppTableCellDirective,
        AppTableComponent,
        ButtonComponent,
        DatePipe,
        LoadingSpinnerComponent,
        MarketSkippedEntriesComponent,
        MatTooltip,
        PluginBadgeComponent,
        TooltipOnOverflowDirective,
    ],
    templateUrl: './market-sources-page.component.html',
    styleUrl: './market-sources-page.component.scss',
})
export class MarketSourcesPageComponent implements OnInit {
    protected readonly sources = signal<MarketSource[]>([]);
    protected readonly isLoading = signal(true);
    protected readonly loadError = signal<string | null>(null);
    protected readonly countLabel = computed(() => {
        const count = this.sources().length;
        return `${count} ${count === 1 ? 'source' : 'sources'}`;
    });
    protected readonly rows = computed<TableRow[]>(() => this.sources().map((source) => ({ id: source.id })));
    private readonly busyIds = signal<ReadonlySet<number>>(new Set());
    private readonly entriesById = computed(
        () => new Map(this.sources().map((source) => [source.id, toEntry(source)] as const))
    );

    protected readonly columns = COLUMNS;

    private readonly api = inject(MarketSourcesApiService);
    private readonly dialogs = inject(PluginDialogsService);
    private readonly confirmation = inject(ConfirmationDialogService);
    private readonly toast = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        this.load();
    }

    protected load(): void {
        this.isLoading.set(true);
        this.loadError.set(null);
        this.api
            .listSources()
            .pipe(
                finalize(() => this.isLoading.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (sources) => this.sources.set(sources),
                error: (error: unknown) =>
                    this.loadError.set(toPluginErrorView(error, "Couldn't load the market sources.").message),
            });
    }

    protected entryOf(row: TableRow): SourceEntry | undefined {
        return this.entriesById().get(row['id'] as number);
    }

    protected isBusy(entry: SourceEntry): boolean {
        return this.busyIds().has(entry.id);
    }

    protected syncLabel(entry: SourceEntry): string {
        return `Sync ${entry.name} now`;
    }

    protected removeLabel(entry: SourceEntry): string {
        return `Remove ${entry.name}`;
    }

    protected addSource(): void {
        this.dialogs
            .openAddMarketSource()
            .pipe(
                filter((source): source is MarketSource => source !== undefined),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((source) => {
                this.insertSource(source);
                this.toast.success(`${source.name} is added. Sync it to list its plugins in the Store.`);
            });
    }

    /** A market that fails still answers with the source, now failing: the row shows why. */
    protected syncSource(entry: SourceEntry): void {
        if (this.isBusy(entry)) return;
        this.setBusy(entry.id, true);
        this.api
            .syncSource(entry.id)
            .pipe(
                finalize(() => this.setBusy(entry.id, false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (source) => {
                    this.replaceSource(source);
                    const synced = toEntry(source);
                    if (synced.failure !== null) {
                        this.toast.warning(`Couldn't sync ${source.name}: ${synced.failure}`);
                    } else {
                        this.toast.success(`${source.name} is synced: ${pluralPlugins(source.listing_count)} listed.`);
                    }
                },
                error: (error: unknown) => {
                    this.toast.error(toPluginErrorView(error, "Couldn't sync the market.").message);
                    // The source may have been removed meanwhile: show the list as it is now.
                    this.load();
                },
            });
    }

    protected removeSource(entry: SourceEntry): void {
        if (this.isBusy(entry)) return;
        this.confirmation
            .confirm({
                title: 'Remove the market source?',
                message:
                    `Remove <strong>${escapeHtml(entry.name)}</strong>? Its plugins leave the Store. Plugins already ` +
                    'installed keep running.',
                type: 'danger',
                confirmText: 'Remove',
                cancelText: 'Cancel',
            })
            .pipe(
                filter((answer) => answer === true),
                switchMap(() => {
                    this.setBusy(entry.id, true);
                    return this.api.removeSource(entry.id).pipe(finalize(() => this.setBusy(entry.id, false)));
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: () => {
                    this.sources.update((sources) => sources.filter((source) => source.id !== entry.id));
                    this.toast.success(`${entry.name} is removed.`);
                },
                error: (error: unknown) => {
                    this.toast.error(toPluginErrorView(error, "Couldn't remove the market source.").message);
                    this.load();
                },
            });
    }

    /** Where the server would list it: by name, ignoring case. */
    private insertSource(added: MarketSource): void {
        this.sources.update((sources) => {
            const index = sources.findIndex((source) => compareByName(source, added) > 0);
            return index === -1 ? [...sources, added] : [...sources.slice(0, index), added, ...sources.slice(index)];
        });
    }

    private replaceSource(updated: MarketSource): void {
        this.sources.update((sources) => sources.map((source) => (source.id === updated.id ? updated : source)));
    }

    private setBusy(sourceId: number, busy: boolean): void {
        this.busyIds.update((ids) => {
            const next = new Set(ids);
            if (busy) next.add(sourceId);
            else next.delete(sourceId);
            return next;
        });
    }
}

function toEntry(source: MarketSource): SourceEntry {
    const { sync } = source;
    const isFailing = sync.status === 'failing';
    return {
        id: source.id,
        name: source.name,
        url: source.url,
        statusLabel: SYNC_STATUS_LABELS[sync.status],
        statusTone: SYNC_STATUS_TONES[sync.status],
        failure: isFailing ? storedFailureText(sync) : null,
        lastAttemptAt: sync.last_attempt_at,
        lastAttempt: sync.last_attempt_at ? getRelativeTime(sync.last_attempt_at) : null,
        lastSuccess: isFailing ? lastSuccessText(sync.last_success_at) : null,
        listingCount: source.listing_count,
        skippedEntryCount: sync.skipped_entry_count,
        skippedEntries: sync.skipped_entries,
    };
}

/**
 * The server's own detail of a stored failure is the only record of what went wrong (the key that signed after a
 * rotation, the fields that are invalid), so it comes first; the code's text when there is none.
 */
function storedFailureText(sync: MarketSourceSync): string {
    return sync.error_message || pluginErrorMessage(sync.error_code, null, 'The last sync failed.');
}

function compareByName(first: MarketSource, second: MarketSource): number {
    return first.name.toLowerCase().localeCompare(second.name.toLowerCase());
}

function lastSuccessText(lastSuccessAt: string | null): string {
    return lastSuccessAt ? `Last good sync ${getRelativeTime(lastSuccessAt)}` : 'No good sync yet';
}

function pluralPlugins(count: number): string {
    return `${count} ${count === 1 ? 'plugin' : 'plugins'}`;
}
