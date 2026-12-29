import { DatePipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import {
    AppTableCellDirective,
    AppTableColumnDef,
    AppTableComponent,
    ButtonComponent,
    ConfirmationDialogData,
    ConfirmationDialogService,
    LoadingSpinnerComponent,
    SelectComponent,
    SelectItem,
    StatusBadgeComponent,
    StatusBadgeTone,
    TableRow,
    ToggleSwitchComponent,
} from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { escapeHtml, getRelativeTime } from '@shared/utils';
import {
    catchError,
    defer,
    EMPTY,
    exhaustMap,
    filter,
    finalize,
    interval,
    map,
    Observable,
    of,
    Subject,
    switchMap,
    takeUntil,
    takeWhile,
    timer,
} from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { MarketCaCertificateListComponent } from '../../components/market-ca-certificate-list/market-ca-certificate-list.component';
import { MarketKeyProposalBannerComponent } from '../../components/market-key-proposal-banner/market-key-proposal-banner.component';
import { MarketSkippedEntriesComponent } from '../../components/market-skipped-entries/market-skipped-entries.component';
import {
    MarketCaCertificate,
    MarketProposedKey,
    MarketSkippedEntry,
    MarketSource,
    MarketSourceSync,
    MarketSourceUpdateRequest,
    MarketSyncActivity,
    MarketSyncStatus,
    MarketUpdatePolicy,
} from '../../models/market.model';
import { MarketSourcesApiService } from '../../services/market-sources-api.service';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { pluginErrorMessage, toPluginErrorView } from '../../utils/plugin-error-message.util';
import { MarketSourceBoard } from './market-source-board';

const SYNC_STATUS_LABELS: Readonly<Record<MarketSyncStatus, string>> = {
    never_synced: 'Never synced',
    ok: 'OK',
    failing: 'Failing',
};

const SYNC_STATUS_TONES: Readonly<Record<MarketSyncStatus, StatusBadgeTone>> = {
    never_synced: 'neutral',
    ok: 'success',
    failing: 'error',
};

/** What a source shows while its sync is under way; nothing while idle. */
const SYNC_ACTIVITY_LABELS: Readonly<Record<MarketSyncActivity, string | null>> = {
    idle: null,
    queued: 'Waiting to sync',
    running: 'Syncing…',
};

/** A queued sync waits; a running one is in progress. */
const SYNC_ACTIVITY_TONES: Readonly<Record<MarketSyncActivity, StatusBadgeTone>> = {
    idle: 'neutral',
    queued: 'neutral',
    running: 'info',
};

/** How often a source whose sync is queued or running is read again. */
const SYNC_POLL_INTERVAL_MS = 3_000;
/** How long the page reads the list for, from the last sync it asked for, before it says to refresh later. */
const SYNC_POLL_LIMIT_MS = 10 * 60_000;
/** How often "Next sync in N min" counts down. */
const CLOCK_TICK_MS = 60_000;
/**
 * A scheduled sync this late, with nothing queued, means the scheduler or the worker is not running: the server's own
 * rule for `sync.overdue`, applied here too so the text turns overdue without a new read.
 */
const OVERDUE_AFTER_MS = 15 * 60_000;

const SYNC_UNDER_WAY_TOOLTIP = 'A sync of this source is already under way';
/** The manager service starts the scheduled syncs; a sync long past due usually means it is not running. */
const OVERDUE_TOOLTIP = 'The scheduled sync is late. Check that the manager service is running.';

const COLUMNS: AppTableColumnDef[] = [
    { key: 'market', label: 'Market', width: 'minmax(220px, 2fr)' },
    { key: 'access', label: 'Access', width: 'minmax(200px, 1.4fr)' },
    { key: 'network', label: 'Network', width: 'minmax(240px, 1.6fr)' },
    { key: 'status', label: 'Status', width: 'minmax(220px, 2fr)' },
    { key: 'lastSync', label: 'Last sync', width: 'minmax(140px, 1fr)' },
    { key: 'listings', label: 'Plugins', width: 'minmax(80px, 0.6fr)' },
    { key: 'updates', label: 'Updates', width: 'minmax(220px, 1.2fr)' },
    { key: 'actions', label: 'Actions', width: 'minmax(190px, 1.2fr)', align: 'end' },
];

const UPDATE_POLICY_ITEMS: SelectItem<MarketUpdatePolicy>[] = [
    { name: 'Manual', value: 'manual' },
    { name: 'Automatic when nothing new', value: 'automatic' },
];

/** A key the source trusts, as its row shows it. */
interface PinnedKeyEntry {
    keyId: string;
    fingerprint: string;
    /** The market is replacing it: it keeps signing until the market finishes the rotation. */
    retiring: boolean;
}

/** The source's read token as its row shows it: never the token, only its last 4 characters. */
interface ReadTokenEntry {
    tail: string | null;
    setAt: string | null;
}

/**
 * What a failing row offers next to why it fails: `token` to add or replace the read token the market refused, `key`
 * to confirm the new key the market signs with.
 */
type FailureAction = 'token' | 'key';

/** A network change confirmed on the page: what the question asks, and what the toast says once it is saved. */
interface NetworkChange {
    question: ConfirmationDialogData;
    request: MarketSourceUpdateRequest;
    savedText: (source: MarketSource) => string;
    fallback: string;
}

/** A key a market proposed, with its source, for the notices above the list. */
interface KeyProposal {
    /** Unique in the page. */
    id: string;
    source: MarketSource;
    key: MarketProposedKey;
}

/**
 * The Network column's actions as a row shows them. Each accessible name starts with the visible label, so a voice
 * command that says the label reaches the button.
 */
interface NetworkActions {
    /** "Add certificates", or "Replace certificates" once the source has some. */
    certificatesLabel: string;
    certificatesAriaLabel: string;
    removeCertificatesAriaLabel: string;
    unmarkAriaLabel: string;
    markAriaLabel: string;
}

/** One source as a row shows it. */
interface SourceEntry {
    id: number;
    name: string;
    url: string;
    pinnedKeys: PinnedKeyEntry[];
    /** Only a holder of a read token may read the market. */
    isPrivate: boolean;
    /** `null` while the source has no read token. */
    readToken: ReadTokenEntry | null;
    /** The market is on the company's internal network. */
    isInternalNetwork: boolean;
    /** The CA certificates the source trusts on top of the public ones; only a source on the internal network has any. */
    caCertificates: MarketCaCertificate[];
    networkActions: NetworkActions;
    statusLabel: string;
    statusTone: StatusBadgeTone;
    /** "Waiting to sync" or "Syncing…" while a sync is queued or running; `null` while idle. */
    activityLabel: string | null;
    activityTone: StatusBadgeTone;
    /** When the last accepted index expired, while it has; `null` while it is current. */
    staleSince: string | null;
    /** Why the last sync failed, while the source is failing. */
    failure: string | null;
    failureAction: FailureAction | null;
    lastAttemptAt: string | null;
    lastAttempt: string | null;
    /** When the last good sync was, shown while the source is failing. */
    lastSuccess: string | null;
    /** When the schedule syncs next, or that it is overdue; `null` while a sync is under way. */
    nextSync: string | null;
    /** The scheduled sync is well past due: the scheduler may not be running. */
    isOverdue: boolean;
    listingCount: number;
    updatePolicy: MarketUpdatePolicy;
    /** The Store shows the source's beta versions too. */
    includeBeta: boolean;
    /** What the last good sync left out of the index; still true while the source is failing. */
    skippedEntryCount: number;
    skippedEntries: MarketSkippedEntry[];
}

/**
 * `/workspace/plugin-market/sources`: the markets the deployment reads plugins from, how their last sync went, whether
 * one is under way, when the next is due and whether a source's listing has expired, how plugins installed from each
 * take its newer versions, and Add source, Sync now and Remove. SuperAdmin only.
 *
 * Each row shows the keys the source trusts (a retiring one badged) and its read token: whether one is set, its last 4
 * characters and when, never the token, with Add, Replace and Remove. A notice above the list names each key a market
 * proposed, with Confirm. A row failing because the market refused access offers the token next to the reason; one
 * failing because the market signs with an unconfirmed key offers that key. Saving or removing a token and confirming
 * a key queue a sync, which the page follows like Sync now.
 *
 * The Network column says whether a source is on the company's internal network and lists the CA certificates it
 * trusts, each with its fingerprint to copy and when it expires, flagged within 30 days of it. Marking or unmarking a
 * source and removing its certificates ask for confirmation first; adding or replacing them goes through their dialog.
 * Each change queues a sync, which the page follows like Sync now. Unmarking a source removes its certificates too.
 *
 * Updates are Manual (a SuperAdmin reviews each version) or Automatic when nothing new. Choosing automatic first asks
 * for confirmation, saying what the rule is; manual needs none, as it only stops updates arriving by themselves.
 * Under it, "Offer beta versions" lets the Store show the source's beta versions; turning it on first asks for
 * confirmation, saying that automatic updates still install only stable ones. Turning it off needs none: it changes
 * nothing installed.
 *
 * A background worker syncs the sources, on a schedule or when asked. While any source's sync is queued or running the
 * page reads the list again every few seconds, until none is, the page is left, or ten minutes pass from the last sync
 * the page asked for. A toast says how each sync the page asked for (Sync now, Add source) ended, or that it is still
 * under way when the page stops reading; each row's live region says how a scheduled one ended.
 */
@Component({
    selector: 'app-market-sources-page',
    imports: [
        AppTableCellDirective,
        AppTableComponent,
        ButtonComponent,
        DatePipe,
        LoadingSpinnerComponent,
        MarketCaCertificateListComponent,
        MarketKeyProposalBannerComponent,
        MarketSkippedEntriesComponent,
        MatTooltip,
        StatusBadgeComponent,
        SelectComponent,
        ToggleSwitchComponent,
        TooltipOnOverflowDirective,
    ],
    templateUrl: './market-sources-page.component.html',
    styleUrl: './market-sources-page.component.scss',
})
export class MarketSourcesPageComponent implements OnInit {
    protected readonly isLoading = signal(true);
    protected readonly loadError = signal<string | null>(null);
    protected readonly countLabel = computed(() => {
        const count = this.sources().length;
        return `${count} ${count === 1 ? 'source' : 'sources'}`;
    });
    protected readonly rows = computed<TableRow[]>(() => this.sources().map((source) => ({ id: source.id })));
    /** Every key a market proposed, source by source in the list's order. */
    protected readonly proposals = computed<KeyProposal[]>(() =>
        this.sources().flatMap((source) =>
            source.proposed_keys.map((key) => ({ id: `${source.id}:${key.public_key}`, source, key }))
        )
    );
    private readonly busyIds = signal<ReadonlySet<number>>(new Set());
    /**
     * The update policy a row shows while its change is being confirmed or saved. The select shows the option picked at
     * once, and the page renders it before the confirmation or the server answers; once the change is refused or not
     * confirmed, dropping it moves the binding back, which puts the select back on the source's policy.
     */
    private readonly pendingPolicies = signal<ReadonlyMap<number, MarketUpdatePolicy>>(new Map());
    /**
     * Whether beta versions are offered, as a row shows it while its change is being confirmed or saved: the switch
     * moves at once, and dropping the change once it is refused or not confirmed moves it back, as for the policy.
     */
    private readonly pendingIncludeBeta = signal<ReadonlyMap<number, boolean>>(new Map());
    /**
     * Moves on every minute, so the next sync counts down and turns due or overdue, and a CA certificate turns close to
     * its expiry or expired, without a new read.
     */
    protected readonly now = signal(Date.now());
    private readonly entriesById = computed(() => {
        const now = this.now();
        return new Map(this.sources().map((source) => [source.id, toEntry(source, now)] as const));
    });
    private readonly hasSyncUnderWay = computed(() => this.sources().some((source) => source.sync.activity !== 'idle'));

    protected readonly columns = COLUMNS;
    protected readonly overdueTooltip = OVERDUE_TOOLTIP;
    protected readonly updatePolicyItems = UPDATE_POLICY_ITEMS;

    private readonly board = new MarketSourceBoard();
    private readonly sources = this.board.sources;
    private readonly api = inject(MarketSourcesApiService);
    private readonly dialogs = inject(PluginDialogsService);
    private readonly confirmation = inject(ConfirmationDialogService);
    private readonly toast = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);
    /** The syncs this page asked for and has not said the end of yet. */
    private readonly requestedIds = new Set<number>();
    /** (Re)starts reading the list; the ten minutes count from here. */
    private readonly pollStarts = new Subject<void>();
    /** Stops reading the list after a refusal that will not change by itself. */
    private readonly pollStops = new Subject<void>();
    private isPolling = false;

    ngOnInit(): void {
        interval(CLOCK_TICK_MS)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.now.set(Date.now()));
        this.pollStarts
            .pipe(
                switchMap(() => this.pollList()),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
        this.load();
    }

    protected load(): void {
        this.isLoading.set(true);
        this.loadError.set(null);
        this.readList()
            .pipe(
                finalize(() => this.isLoading.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: () => this.afterChange(),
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

    /** A second sync waits until the one under way ends. */
    protected canSync(entry: SourceEntry): boolean {
        return !this.isBusy(entry) && entry.activityLabel === null;
    }

    /** Says why Sync now waits while a sync is under way; else none (its label shows). */
    protected syncTooltip(entry: SourceEntry): string | undefined {
        return entry.activityLabel === null ? undefined : SYNC_UNDER_WAY_TOOLTIP;
    }

    protected syncLabel(entry: SourceEntry): string {
        return `Sync ${entry.name} now`;
    }

    protected removeLabel(entry: SourceEntry): string {
        return `Remove ${entry.name}`;
    }

    protected tokenActionLabel(entry: SourceEntry): string {
        return entry.readToken ? 'Replace token' : 'Add token';
    }

    /** Starts with the visible label, so a voice command that says it reaches the button. */
    protected tokenActionAriaLabel(entry: SourceEntry): string {
        return `${this.tokenActionLabel(entry)} for ${entry.name}`;
    }

    protected removeTokenLabel(entry: SourceEntry): string {
        return `Remove token for ${entry.name}`;
    }

    /** The policy the row's select shows: the one being confirmed or saved, else the source's. */
    protected shownPolicy(entry: SourceEntry): MarketUpdatePolicy {
        return this.pendingPolicies().get(entry.id) ?? entry.updatePolicy;
    }

    /** The switch shows the change being confirmed or saved, else the source's own setting. */
    protected shownIncludeBeta(entry: SourceEntry): boolean {
        return this.pendingIncludeBeta().get(entry.id) ?? entry.includeBeta;
    }

    /** Names the row's switch: its visible label, then the source. */
    protected includeBetaLabel(entry: SourceEntry): string {
        return `Offer beta versions from ${entry.name}`;
    }

    /** The id of the hidden text that names the row's Updates select, "Updates of Acme market". */
    protected updatesLabelId(entry: SourceEntry): string {
        return `market-source-${entry.id}-updates`;
    }

    /** Saves the policy picked; automatic only once confirmed. A refusal says why and shows the list as it is now. */
    protected changeUpdatePolicy(entry: SourceEntry, picked: unknown): void {
        if (!isUpdatePolicy(picked) || picked === entry.updatePolicy || this.isBusy(entry)) return;
        this.setPendingPolicy(entry.id, picked);
        const confirmed = picked === 'automatic' ? this.confirmAutomatic(entry) : of(true);
        confirmed
            .pipe(
                switchMap((answer) => {
                    if (!answer) {
                        this.setPendingPolicy(entry.id, null);
                        return EMPTY;
                    }
                    this.setBusy(entry.id, true);
                    return this.api.updateSource(entry.id, { update_policy: picked }).pipe(
                        finalize(() => {
                            this.setBusy(entry.id, false);
                            this.setPendingPolicy(entry.id, null);
                        })
                    );
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (source) => {
                    this.board.applySource(this.board.stamp(), source);
                    this.toast.success(policyChangedText(source));
                },
                error: (error: unknown) => {
                    this.toast.error(
                        toPluginErrorView(error, "Couldn't change how the source updates plugins.").message
                    );
                    this.load();
                },
            });
    }

    /**
     * Offers the source's beta versions in the Store once confirmed, or stops offering them at once. A refusal says why
     * and shows the list as it is now.
     */
    protected changeIncludeBeta(entry: SourceEntry, include: boolean): void {
        if (include === entry.includeBeta || this.isBusy(entry)) return;
        this.setPendingIncludeBeta(entry.id, include);
        const confirmed = include ? this.confirmIncludeBeta(entry) : of(true);
        confirmed
            .pipe(
                switchMap((answer) => {
                    if (!answer) {
                        this.setPendingIncludeBeta(entry.id, null);
                        return EMPTY;
                    }
                    this.setBusy(entry.id, true);
                    return this.api.updateSource(entry.id, { include_beta: include }).pipe(
                        finalize(() => {
                            this.setBusy(entry.id, false);
                            this.setPendingIncludeBeta(entry.id, null);
                        })
                    );
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (source) => {
                    this.board.applySource(this.board.stamp(), source);
                    this.toast.success(includeBetaChangedText(source));
                },
                error: (error: unknown) => {
                    this.toast.error(
                        toPluginErrorView(error, "Couldn't change whether the source offers beta versions.").message
                    );
                    this.load();
                },
            });
    }

    protected addSource(): void {
        this.dialogs
            .openAddMarketSource()
            .pipe(
                filter((source): source is MarketSource => source !== undefined),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((source) => {
                this.board.applySource(this.board.stamp(), source);
                this.toast.success(
                    `${source.name} is added and syncing now. Its plugins show in the Store once it ends.`
                );
                this.followRequested(source.id);
            });
    }

    /** Queues a sync; the page reads the list until it ends and then says how. */
    protected syncSource(entry: SourceEntry): void {
        if (!this.canSync(entry)) return;
        this.setBusy(entry.id, true);
        this.api
            .syncSource(entry.id)
            .pipe(
                finalize(() => this.setBusy(entry.id, false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (source) => {
                    this.board.applySource(this.board.stamp(), source);
                    this.followRequested(source.id);
                },
                error: (error: unknown) => {
                    this.toast.error(toPluginErrorView(error, "Couldn't sync the market.").message);
                    // The source may have been removed meanwhile: show the list as it is now.
                    this.load();
                },
            });
    }

    /** Adds or replaces the read token; the server queues a sync, which the page follows to its end. */
    protected editReadToken(entry: SourceEntry): void {
        const source = this.sourceOf(entry.id);
        if (!source || this.isBusy(entry)) return;
        this.dialogs
            .openMarketReadToken({ source })
            .pipe(
                filter((saved): saved is MarketSource => saved !== undefined),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((saved) => {
                this.board.applySource(this.board.stamp(), saved);
                this.toast.success(`The read token of ${saved.name} is saved. Syncing now.`);
                this.followRequested(saved.id);
            });
    }

    /** Removes the read token once confirmed; the server queues a sync, which the page follows to its end. */
    protected removeReadToken(entry: SourceEntry): void {
        if (this.isBusy(entry)) return;
        this.confirmation
            .confirm({
                title: 'Remove the read token?',
                message:
                    `Remove the read token of <strong>${escapeHtml(entry.name)}</strong>? EpicStaff then reads the ` +
                    'market without one.',
                caution: entry.isPrivate
                    ? 'This market is private: its syncs and installs from it fail until you add a token again.'
                    : undefined,
                type: 'danger',
                confirmText: 'Remove token',
                cancelText: 'Cancel',
            })
            .pipe(
                filter((answer) => answer === true),
                switchMap(() => {
                    this.setBusy(entry.id, true);
                    return this.api.removeReadToken(entry.id).pipe(finalize(() => this.setBusy(entry.id, false)));
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (source) => {
                    this.board.applySource(this.board.stamp(), source);
                    this.toast.success(`The read token of ${source.name} is removed. Syncing now.`);
                    this.followRequested(source.id);
                },
                error: (error: unknown) => {
                    this.toast.error(toPluginErrorView(error, "Couldn't remove the read token.").message);
                    this.load();
                },
            });
    }

    /**
     * Opens the confirmation of a proposed key. Once confirmed the server queues a sync, which the page follows to its
     * end; when the market no longer proposes the key, the list is read again.
     */
    protected reviewProposal(source: MarketSource, key: MarketProposedKey): void {
        this.dialogs
            .openConfirmMarketKey({ source, key })
            .pipe(
                filter((result) => result !== undefined),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((result) => {
                if (result.outcome === 'stale') {
                    this.load();
                    return;
                }
                this.board.applySource(this.board.stamp(), result.source);
                this.toast.success(`Key ${key.key_id} of ${result.source.name} is confirmed. Syncing now.`);
                this.followRequested(result.source.id);
            });
    }

    /** The action next to why a row fails: the read token the market refused, or the new key it signs with. */
    protected fixFailure(entry: SourceEntry): void {
        if (entry.failureAction === 'token') {
            this.editReadToken(entry);
            return;
        }
        const source = this.sourceOf(entry.id);
        const key = source ? unconfirmedKeyOf(source) : undefined;
        if (source && key) this.reviewProposal(source, key);
    }

    protected failureActionLabel(entry: SourceEntry): string {
        return entry.failureAction === 'key' ? 'Confirm new key…' : this.tokenActionLabel(entry);
    }

    protected failureActionAriaLabel(entry: SourceEntry): string {
        return entry.failureAction === 'key' ? `Confirm new key for ${entry.name}` : this.tokenActionAriaLabel(entry);
    }

    /** Marks the source as on the internal network once confirmed; the server queues a sync, which the page follows. */
    protected markInternalNetwork(entry: SourceEntry): void {
        this.changeNetwork(entry, {
            question: {
                title: 'Mark the source as on the internal network?',
                message:
                    `EpicStaff may then reach <strong>${escapeHtml(entry.name)}</strong> at an address inside your ` +
                    'company network. Do this only for a market that runs there.',
                caution:
                    'The server administrator must allow markets on the internal network first; until then the ' +
                    'server refuses the change.',
                type: 'warning',
                confirmText: 'Mark internal',
                cancelText: 'Cancel',
            },
            request: { internal_network: true },
            savedText: (source) => `${source.name} is marked as on the internal network. Syncing now.`,
            fallback: "Couldn't mark the source as on the internal network.",
        });
    }

    /**
     * Unmarks the source once confirmed, which removes its CA certificates too; the server queues a sync, which the page
     * follows.
     */
    protected unmarkInternalNetwork(entry: SourceEntry): void {
        this.changeNetwork(entry, {
            question: {
                title: 'Unmark the internal network?',
                message:
                    `EpicStaff then reaches <strong>${escapeHtml(entry.name)}</strong> only at public internet ` +
                    'addresses. If the market runs inside your company network, its syncs fail.',
                caution: entry.caCertificates.length > 0 ? 'Its CA certificates are removed too.' : undefined,
                type: 'danger',
                confirmText: 'Unmark internal',
                cancelText: 'Cancel',
            },
            request: { internal_network: false },
            savedText: (source) => `${source.name} is no longer marked as on the internal network. Syncing now.`,
            fallback: "Couldn't unmark the internal network.",
        });
    }

    /** Adds or replaces the CA certificates; the server queues a sync, which the page follows to its end. */
    protected editCaCertificates(entry: SourceEntry): void {
        const source = this.sourceOf(entry.id);
        if (!source || this.isBusy(entry)) return;
        this.dialogs
            .openMarketCaCertificates({ source })
            .pipe(
                filter((saved): saved is MarketSource => saved !== undefined),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((saved) => {
                this.board.applySource(this.board.stamp(), saved);
                this.toast.success(`The CA certificates of ${saved.name} are saved. Syncing now.`);
                this.followRequested(saved.id);
            });
    }

    /** Removes the CA certificates once confirmed; the server queues a sync, which the page follows to its end. */
    protected removeCaCertificates(entry: SourceEntry): void {
        this.changeNetwork(entry, {
            question: {
                title: 'Remove the CA certificates?',
                message:
                    `Remove the CA certificates of <strong>${escapeHtml(entry.name)}</strong>? EpicStaff then trusts ` +
                    'only the public certificate authorities for it.',
                caution:
                    "If your company's own certificate authority signed the market's certificate, its syncs fail " +
                    'until you add the certificates again.',
                type: 'danger',
                confirmText: 'Remove certificates',
                cancelText: 'Cancel',
            },
            request: { internal_ca_certificates: null },
            savedText: (source) => `The CA certificates of ${source.name} are removed. Syncing now.`,
            fallback: "Couldn't remove the CA certificates.",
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
                    this.requestedIds.delete(entry.id);
                    this.board.applyRemoved(this.board.stamp(), entry.id);
                    this.toast.success(`${entry.name} is removed.`);
                },
                error: (error: unknown) => {
                    this.toast.error(toPluginErrorView(error, "Couldn't remove the market source.").message);
                    this.load();
                },
            });
    }

    /**
     * Saves a network change once confirmed and follows the sync it queued. A refusal (the server's switch is off, the
     * source is gone) says why and shows the list as it is now.
     */
    private changeNetwork(entry: SourceEntry, change: NetworkChange): void {
        if (this.isBusy(entry)) return;
        this.confirmation
            .confirm(change.question)
            .pipe(
                filter((answer) => answer === true),
                switchMap(() => {
                    this.setBusy(entry.id, true);
                    return this.api
                        .updateSource(entry.id, change.request)
                        .pipe(finalize(() => this.setBusy(entry.id, false)));
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (source) => {
                    this.board.applySource(this.board.stamp(), source);
                    this.toast.success(change.savedText(source));
                    this.followRequested(source.id);
                },
                error: (error: unknown) => {
                    this.toast.error(toPluginErrorView(error, change.fallback).message);
                    this.load();
                },
            });
    }

    private sourceOf(sourceId: number): MarketSource | undefined {
        return this.sources().find((source) => source.id === sourceId);
    }

    /** Reads the whole list, stamped when asked for, so an older answer never overwrites a newer one. */
    private readList(): Observable<void> {
        return defer(() => {
            const stamp = this.board.stamp();
            return this.api.listSources().pipe(map((sources) => this.board.applyList(stamp, sources)));
        });
    }

    /**
     * Reads the list every few seconds while a sync is under way. A failed read the server or the network may recover
     * from is tried again at the next one; any other stops the reading with one toast.
     */
    private pollList(): Observable<void> {
        return defer(() => {
            this.isPolling = true;
            return timer(SYNC_POLL_INTERVAL_MS, SYNC_POLL_INTERVAL_MS);
        }).pipe(
            takeWhile(() => this.hasSyncUnderWay()),
            exhaustMap(() =>
                this.readList().pipe(
                    catchError((error: unknown) => {
                        if (!isTransient(error)) {
                            this.toast.error(
                                toPluginErrorView(error, "Couldn't check how the syncs are going.").message
                            );
                            this.pollStops.next();
                        }
                        return EMPTY;
                    })
                )
            ),
            map(() => this.afterChange()),
            takeUntil(timer(SYNC_POLL_LIMIT_MS).pipe(map(() => this.sayStillUnderWay()))),
            takeUntil(this.pollStops),
            finalize(() => (this.isPolling = false))
        );
    }

    /** A sync the page asked for: its end gets a toast, and the ten minutes start again. */
    private followRequested(sourceId: number): void {
        this.requestedIds.add(sourceId);
        this.afterChange(true);
    }

    /**
     * Says how each sync the page asked for ended, and reads the list while a sync is under way: from now on when
     * `restartPolling`, else on from where the reading is.
     */
    private afterChange(restartPolling = false): void {
        for (const sourceId of [...this.requestedIds]) {
            const source = this.sources().find((listed) => listed.id === sourceId);
            if (source?.sync.activity === 'idle') this.announceOutcome(source);
            if (!source || source.sync.activity === 'idle') this.requestedIds.delete(sourceId);
        }
        if (this.hasSyncUnderWay() && (restartPolling || !this.isPolling)) this.pollStarts.next();
    }

    /** A market that fails leaves the source failing, not an HTTP error: the row and the toast say why. */
    private announceOutcome(source: MarketSource): void {
        const failure = storedFailureOf(source);
        if (failure !== null) {
            this.toast.warning(`Couldn't sync ${source.name}: ${failure}`);
        } else {
            this.toast.success(`${source.name} is synced: ${pluralPlugins(source.listing_count)} listed.`);
        }
    }

    /** The page stops reading: one toast for the syncs it asked for that are still under way. */
    private sayStillUnderWay(): void {
        const underWay = this.sources().filter(
            (source) => this.requestedIds.has(source.id) && source.sync.activity !== 'idle'
        );
        this.requestedIds.clear();
        if (underWay.length === 1) {
            const [source] = underWay;
            const state =
                source.sync.activity === 'queued' ? 'is still waiting for the background worker' : 'is still syncing';
            this.toast.info(`${source.name} ${state}. Refresh the page later to see how the sync ended.`);
        } else if (underWay.length > 1) {
            this.toast.info(
                `${underWay.length} sources are still syncing. Refresh the page later to see how their syncs ended.`
            );
        }
    }

    /** The rule in plain words: what installs by itself, what waits, and what happens when an update fails. */
    private confirmAutomatic(entry: SourceEntry): Observable<boolean> {
        return this.confirmation
            .confirm({
                title: 'Update plugins automatically?',
                message:
                    `After each sync of <strong>${escapeHtml(entry.name)}</strong>, a plugin installed from it updates ` +
                    'by itself to a newer version only when that version asks for nothing new: no new access, outbound ' +
                    'hosts, public addresses, user permissions, settings, database, backend or signer, no database ' +
                    'migrations or upgrade hook, and no change to its name, description, publisher, icons, app menu ' +
                    'or the texts it shows. Any other version waits for your review.',
                caution:
                    'EpicStaff cancels a failed automatic update by itself, so the previous version runs again, ' +
                    'unless someone has started a restore of it. SuperAdmins are emailed about it. The change ' +
                    'applies from the next sync.',
                type: 'warning',
                confirmText: 'Update automatically',
                cancelText: 'Keep manual',
            })
            .pipe(map((answer) => answer === true));
    }

    /** What turning it on changes, and what it does not: automatic updates stay on stable versions. */
    private confirmIncludeBeta(entry: SourceEntry): Observable<boolean> {
        return this.confirmation
            .confirm({
                title: 'Offer beta versions?',
                message:
                    `The Store then shows the beta versions of <strong>${escapeHtml(entry.name)}</strong> too, marked ` +
                    'Beta, and a SuperAdmin may install one or update a plugin to one. Automatic updates still install ' +
                    'only stable versions.',
                caution: 'Beta versions are pre-releases for testing: they may change before their stable release.',
                type: 'warning',
                confirmText: 'Offer beta versions',
                cancelText: 'Cancel',
            })
            .pipe(map((answer) => answer === true));
    }

    private setPendingIncludeBeta(sourceId: number, include: boolean | null): void {
        this.pendingIncludeBeta.update((pending) => {
            const next = new Map(pending);
            if (include === null) next.delete(sourceId);
            else next.set(sourceId, include);
            return next;
        });
    }

    private setPendingPolicy(sourceId: number, policy: MarketUpdatePolicy | null): void {
        this.pendingPolicies.update((policies) => {
            const next = new Map(policies);
            if (policy) next.set(sourceId, policy);
            else next.delete(sourceId);
            return next;
        });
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

function toEntry(source: MarketSource, now: number): SourceEntry {
    const { sync } = source;
    const isFailing = sync.status === 'failing';
    const isOverdue = isScheduleOverdue(sync, now);
    return {
        id: source.id,
        name: source.name,
        url: source.url,
        pinnedKeys: source.pinned_keys.map((key) => ({
            keyId: key.key_id,
            fingerprint: key.fingerprint,
            retiring: key.market_status === 'retiring',
        })),
        isPrivate: source.access === 'token',
        readToken: source.read_token.configured
            ? { tail: source.read_token.tail, setAt: source.read_token.set_at }
            : null,
        isInternalNetwork: source.internal_network,
        caCertificates: source.internal_ca_certificates,
        networkActions: toNetworkActions(source),
        statusLabel: SYNC_STATUS_LABELS[sync.status],
        statusTone: SYNC_STATUS_TONES[sync.status],
        activityLabel: SYNC_ACTIVITY_LABELS[sync.activity],
        activityTone: SYNC_ACTIVITY_TONES[sync.activity],
        // `stale` is the server's own "expired by now"; it is never true without an expiry.
        staleSince: sync.stale ? sync.index_expires_at : null,
        failure: storedFailureOf(source),
        failureAction: failureActionOf(source),
        lastAttemptAt: sync.last_attempt_at,
        lastAttempt: sync.last_attempt_at ? getRelativeTime(sync.last_attempt_at) : null,
        lastSuccess: isFailing ? lastSuccessText(sync.last_success_at) : null,
        nextSync: isOverdue ? 'Scheduled sync overdue' : nextSyncText(sync, now),
        isOverdue,
        listingCount: source.listing_count,
        updatePolicy: source.update_policy,
        includeBeta: source.include_beta,
        skippedEntryCount: sync.skipped_entry_count,
        skippedEntries: sync.skipped_entries,
    };
}

function toNetworkActions(source: MarketSource): NetworkActions {
    const certificatesLabel = source.internal_ca_certificates.length > 0 ? 'Replace certificates' : 'Add certificates';
    return {
        certificatesLabel,
        certificatesAriaLabel: `${certificatesLabel} for ${source.name}`,
        removeCertificatesAriaLabel: `Remove certificates for ${source.name}`,
        unmarkAriaLabel: `Unmark internal for ${source.name}`,
        markAriaLabel: `Mark internal for ${source.name}`,
    };
}

/**
 * Why the last sync failed, while the source is failing. The server's own detail of a stored failure is the only record
 * of what went wrong (the key that signed after a rotation, the fields that are invalid), so it comes first; the code's
 * text when there is none.
 */
function storedFailureOf(source: MarketSource): string | null {
    const { sync } = source;
    if (sync.status !== 'failing') return null;
    return sync.error_message || pluginErrorMessage(sync.error_code, null, 'The last sync failed.');
}

/**
 * What a failing source offers next to its reason: Replace token for a market that refused the token it has (one with
 * no token already shows Add token beside "No read token"), the new key for one that signs with a key waiting for
 * confirmation (when the source still has a proposal to confirm).
 */
function failureActionOf(source: MarketSource): FailureAction | null {
    if (source.sync.status !== 'failing') return null;
    if (source.sync.error_code === 'market_access_denied' && source.read_token.configured) return 'token';
    if (source.sync.error_code === 'market_key_unconfirmed' && unconfirmedKeyOf(source)) return 'key';
    return null;
}

/**
 * The proposal a `market_key_unconfirmed` failure is about: the one whose fingerprint or key id the stored message
 * names, else the oldest; `undefined` while the source has none.
 */
function unconfirmedKeyOf(source: MarketSource): MarketProposedKey | undefined {
    const message = source.sync.error_message ?? '';
    const named = source.proposed_keys.find((key) => message.includes(key.fingerprint) || message.includes(key.key_id));
    return named ?? source.proposed_keys[0];
}

function lastSuccessText(lastSuccessAt: string | null): string {
    return lastSuccessAt ? `Last good sync ${getRelativeTime(lastSuccessAt)}` : 'No good sync yet';
}

/** Overdue only while nothing is queued or running: then a sync is under way after all. */
function isScheduleOverdue(sync: MarketSourceSync, now: number): boolean {
    if (sync.activity !== 'idle') return false;
    if (sync.overdue) return true;
    if (!sync.next_scheduled_at) return false;
    return now - new Date(sync.next_scheduled_at).getTime() > OVERDUE_AFTER_MS;
}

/** When the schedule syncs next, while no sync is under way; a source with no time set is due now. */
function nextSyncText(sync: MarketSourceSync, now: number): string | null {
    if (sync.activity !== 'idle') return null;
    if (!sync.next_scheduled_at) return 'Next sync due now';
    const minutes = Math.ceil((new Date(sync.next_scheduled_at).getTime() - now) / 60_000);
    if (Number.isNaN(minutes)) return null;
    if (minutes <= 0) return 'Next sync due now';
    if (minutes < 60) return `Next sync in ${minutes} min`;
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return `Next sync in ${hours} h${rest > 0 ? ` ${rest} min` : ''}`;
}

/** No answer, or a server error: the next read may succeed. Any other refusal will not change by itself. */
function isTransient(error: unknown): boolean {
    return error instanceof HttpErrorResponse && (error.status === 0 || error.status >= 500);
}

function isUpdatePolicy(value: unknown): value is MarketUpdatePolicy {
    return UPDATE_POLICY_ITEMS.some((item) => item.value === value);
}

function policyChangedText(source: MarketSource): string {
    return source.update_policy === 'automatic'
        ? `Plugins from ${source.name} now update automatically when a version asks for nothing new, from the next sync.`
        : `Plugins from ${source.name} now wait for your review before they update.`;
}

function includeBetaChangedText(source: MarketSource): string {
    return source.include_beta
        ? `The Store now shows the beta versions of ${source.name}. Automatic updates still install only stable ones.`
        : `The Store no longer shows the beta versions of ${source.name}. Beta versions already installed keep running, ` +
              'and a later stable version is offered as their update.';
}

function pluralPlugins(count: number): string {
    return `${count} ${count === 1 ? 'plugin' : 'plugins'}`;
}
