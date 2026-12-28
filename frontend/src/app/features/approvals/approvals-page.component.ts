import { Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Router, RouterLink } from '@angular/router';
import {
    AppSvgIconComponent,
    ButtonComponent,
    FetchErrorStateComponent,
    LoadingSpinnerComponent,
    NumberStepperComponent,
    PaginationControlsComponent,
    SearchComponent,
    SelectComponent,
    SelectItem,
    TabButtonComponent,
} from '@shared/components';
import { ServerErrorItem } from '@shared/directives';
import {
    extractErrorCode,
    extractErrorContext,
    extractFieldErrors,
    extractServerMessage,
    flowUrl,
    httpFailureReason,
    tickingNow,
} from '@shared/utils';
import { auditTime, debounce, debounceTime, map, of, Subject, Subscription, timer } from 'rxjs';

import { ToastService } from '../../services/notifications';
import {
    APPROVAL_OUTCOMES,
    ApprovalRequestRowComponent,
} from './components/approval-request-row/approval-request-row.component';
import {
    ALREADY_DECIDED,
    ApprovalClosedStatus,
    ApprovalListOrder,
    ApprovalListStatus,
    ApprovalLiveUpdate,
    ApprovalRequest,
    ApprovalResponseType,
    DecideApprovalRequest,
} from './models/approval-request.model';
import { ApprovalLiveUpdatesService } from './services/approval-live-updates.service';
import { ApprovalsApiService } from './services/approvals-api.service';

const DEFAULT_PAGE_SIZE = 20;
const MIN_PAGE_SIZE = 10;
const MAX_PAGE_SIZE = 200;
const PAGE_SIZE_STEP = 10;
const SEARCH_DEBOUNCE_MS = 300;
/** Typing a size into the stepper emits every keystroke: read once the number settles. */
const PAGE_SIZE_DEBOUNCE_MS = 300;
/** Several requests often open or close together: one read for them all. */
const LIVE_RELOAD_DEBOUNCE_MS = 300;
/** The time left shows whole minutes, so it moves on once a minute. */
const TIME_LEFT_TICK_MS = 60_000;
/** The toolbar filters' value for "no filter". */
const ALL = 'all';
/** The decide field of an "Other" answer: its errors show under the row's field, not in a toast. */
const OTHER_ANSWER_FIELD = 'other_answer';

type ResponseTypeFilter = ApprovalResponseType | typeof ALL;
type ClosedStatusFilter = ApprovalClosedStatus | typeof ALL;

interface ApprovalTab {
    status: ApprovalListStatus;
    label: string;
}

/** The requests of one flow on the page, in the order the API sends them. */
interface ApprovalFlowGroup {
    flowId: number;
    name: string;
    /** The flow's total under the tab's filters, not only its rows on this page. */
    count: number;
    canOpenFlow: boolean;
    requests: ApprovalRequest[];
}

const RESPONSE_TYPE_FILTERS: Record<ResponseTypeFilter, string> = {
    [ALL]: 'All types',
    boolean: 'Approve / Reject',
    choices: 'Choices',
    text: 'Text reply',
};

const CLOSED_STATUS_FILTERS: Record<ClosedStatusFilter, string> = {
    [ALL]: 'All statuses',
    approved: APPROVAL_OUTCOMES.approved.label,
    answered: APPROVAL_OUTCOMES.answered.label,
    rejected: APPROVAL_OUTCOMES.rejected.label,
    timed_out: APPROVAL_OUTCOMES.timed_out.label,
    cancelled: APPROVAL_OUTCOMES.cancelled.label,
};

const DEFAULT_ORDERS: Record<ApprovalListStatus, ApprovalListOrder> = { pending: 'oldest', decided: 'newest' };

/** The approval requests the user is a listed approver of: decide the waiting ones, look back at the closed ones. */
@Component({
    selector: 'app-approvals-page',
    imports: [
        RouterLink,
        AppSvgIconComponent,
        ButtonComponent,
        FetchErrorStateComponent,
        LoadingSpinnerComponent,
        NumberStepperComponent,
        PaginationControlsComponent,
        SearchComponent,
        SelectComponent,
        TabButtonComponent,
        ApprovalRequestRowComponent,
    ],
    templateUrl: './approvals-page.component.html',
    styleUrls: ['./approvals-page.component.scss'],
})
export class ApprovalsPageComponent implements OnInit {
    protected readonly activeTab = signal<ApprovalListStatus>('pending');
    protected readonly requests = signal<ApprovalRequest[]>([]);
    protected readonly totalCount = signal(0);
    /** Null until the first page arrives. */
    protected readonly tabCounts = signal<Record<ApprovalListStatus, number> | null>(null);
    protected readonly flowCounts = signal<Record<string, number>>({});
    protected readonly currentPage = signal(1);
    protected readonly pageSize = signal(DEFAULT_PAGE_SIZE);
    /** What is typed into the search field; `search` is what the list was read with. */
    protected readonly searchText = signal('');
    protected readonly search = signal('');
    protected readonly responseType = signal<ResponseTypeFilter>(ALL);
    protected readonly closedStatus = signal<ClosedStatusFilter>(ALL);
    /** Each tab keeps its own order. */
    protected readonly orders = signal(DEFAULT_ORDERS);
    protected readonly isLoading = signal(false);
    protected readonly loadFailed = signal(false);
    /** Requests whose decision is on its way; their buttons wait for the answer. */
    protected readonly decidingIds = signal<ReadonlySet<number>>(new Set());
    /** Per request: the server's errors about the "Other" answer last sent, shown under its field. */
    protected readonly otherAnswerErrors = signal<ReadonlyMap<number, readonly ServerErrorItem[]>>(new Map());
    protected readonly order = computed(() => this.orders()[this.activeTab()]);
    protected readonly sortLabel = computed(() => (this.order() === 'oldest' ? 'Oldest first' : 'Newest first'));
    protected readonly sortHint = computed(() =>
        this.order() === 'oldest' ? 'Show newest first' : 'Show oldest first'
    );
    protected readonly isFiltered = computed(
        () =>
            !!this.search() ||
            this.responseType() !== ALL ||
            (this.activeTab() === 'decided' && this.closedStatus() !== ALL)
    );
    protected readonly pageCount = computed(() => Math.max(1, Math.ceil(this.totalCount() / this.pageSize())));
    protected readonly groups = computed(() => groupByFlow(this.requests(), this.flowCounts()));
    protected readonly now = tickingNow(TIME_LEFT_TICK_MS);

    protected readonly tabs: ApprovalTab[] = [
        { status: 'pending', label: 'Waiting' },
        { status: 'decided', label: 'Closed' },
    ];
    protected readonly responseTypeItems = toSelectItems(RESPONSE_TYPE_FILTERS);
    protected readonly closedStatusItems = toSelectItems(CLOSED_STATUS_FILTERS);
    protected readonly MIN_PAGE_SIZE = MIN_PAGE_SIZE;
    protected readonly MAX_PAGE_SIZE = MAX_PAGE_SIZE;
    protected readonly PAGE_SIZE_STEP = PAGE_SIZE_STEP;

    private readonly approvalsApi = inject(ApprovalsApiService);
    private readonly toast = inject(ToastService);
    private readonly router = inject(Router);
    private readonly destroyRef = inject(DestroyRef);
    private readonly liveUpdates = inject(ApprovalLiveUpdatesService);
    private readonly typedSearches = new Subject<string>();
    private readonly typedPageSizes = new Subject<number>();
    private readonly liveReloads = new Subject<void>();
    /** Rows holding input the approver has not sent. */
    private readonly draftIds = new Set<number>();
    private loadSubscription: Subscription | null = null;
    /** Decisions that took a row off the list; a read started before one of them is out of date. */
    private decidedCount = 0;

    constructor() {
        // A cleared search lists everything at once; typing waits for a pause.
        this.typedSearches
            .pipe(
                map((text) => text.trim()),
                debounce((search) => (search ? timer(SEARCH_DEBOUNCE_MS) : of(search))),
                takeUntilDestroyed()
            )
            .subscribe((search) => {
                if (search === this.search()) return;
                this.search.set(search);
                this.reloadFromFirstPage();
            });
        this.typedPageSizes.pipe(debounceTime(PAGE_SIZE_DEBOUNCE_MS), takeUntilDestroyed()).subscribe((size) => {
            if (size === this.pageSize()) return;
            this.pageSize.set(size);
            this.reloadFromFirstPage();
        });
        this.liveReloads
            .pipe(auditTime(LIVE_RELOAD_DEBOUNCE_MS), takeUntilDestroyed())
            .subscribe(() => this.load(true));
        this.liveUpdates
            .watch()
            .pipe(takeUntilDestroyed())
            .subscribe((update) => this.applyLiveUpdate(update));
    }

    ngOnInit(): void {
        this.load();
    }

    protected selectTab(status: ApprovalListStatus): void {
        if (status === this.activeTab()) return;
        this.activeTab.set(status);
        this.reloadFromFirstPage();
    }

    protected onSearchText(text: string): void {
        this.searchText.set(text);
        this.typedSearches.next(text);
    }

    protected changeResponseType(value: unknown): void {
        if (!isResponseTypeFilter(value) || value === this.responseType()) return;
        this.responseType.set(value);
        this.reloadFromFirstPage();
    }

    protected changeClosedStatus(value: unknown): void {
        if (!isClosedStatusFilter(value) || value === this.closedStatus()) return;
        this.closedStatus.set(value);
        this.reloadFromFirstPage();
    }

    protected toggleOrder(): void {
        const tab = this.activeTab();
        this.orders.update((orders) => ({ ...orders, [tab]: orders[tab] === 'oldest' ? 'newest' : 'oldest' }));
        this.reloadFromFirstPage();
    }

    protected changePage(page: number): void {
        if (page === this.currentPage()) return;
        this.currentPage.set(page);
        this.load();
    }

    /** A size outside the bounds is left alone: the stepper brings it back within them when the field loses focus. */
    protected changePageSize(size: number | null): void {
        if (size === null || size < MIN_PAGE_SIZE || size > MAX_PAGE_SIZE) return;
        this.typedPageSizes.next(size);
    }

    protected openFlow(flowId: number): void {
        void this.router.navigateByUrl(flowUrl(flowId));
    }

    /** A quiet read keeps the rows on screen, and what is typed in them, while it waits. */
    protected load(quiet = false): void {
        const status = this.activeTab();
        const pageSize = this.pageSize();
        const responseType = this.responseType();
        const closedStatus = this.closedStatus();
        const decidedCountAtStart = this.decidedCount;
        const showsProgress = !quiet || this.isLoading() || this.loadFailed();
        this.loadSubscription?.unsubscribe();
        if (showsProgress) {
            this.isLoading.set(true);
            this.loadFailed.set(false);
            // The spinner takes the rows, and their input, off the page.
            this.draftIds.clear();
        }
        this.loadSubscription = this.approvalsApi
            .getRequests({
                status,
                search: this.search(),
                responseType: responseType === ALL ? null : responseType,
                closedStatus: closedStatus === ALL ? null : closedStatus,
                order: this.order(),
                limit: pageSize,
                offset: (this.currentPage() - 1) * pageSize,
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (page) => {
                    // It may still list a row the approver has just decided, with the counts from before.
                    if (decidedCountAtStart !== this.decidedCount) {
                        this.load(true);
                        return;
                    }
                    const lastPage = Math.max(1, Math.ceil(page.count / pageSize));
                    if (page.results.length === 0 && this.currentPage() > lastPage) {
                        this.currentPage.set(lastPage);
                        this.load(quiet);
                        return;
                    }
                    const shownIds = new Set(page.results.map((request) => request.id));
                    for (const id of this.draftIds) if (!shownIds.has(id)) this.draftIds.delete(id);
                    this.requests.set(page.results);
                    this.totalCount.set(page.count);
                    this.tabCounts.set(page.tab_counts);
                    this.flowCounts.set(page.flow_counts);
                    this.isLoading.set(false);
                },
                error: () => {
                    // A quiet read that fails leaves the list as it was.
                    if (!showsProgress) return;
                    this.loadFailed.set(true);
                    this.isLoading.set(false);
                },
            });
    }

    protected isDeciding(requestId: number): boolean {
        return this.decidingIds().has(requestId);
    }

    protected trackDraft(requestId: number, hasDraft: boolean): void {
        if (hasDraft) this.draftIds.add(requestId);
        else this.draftIds.delete(requestId);
    }

    protected otherAnswerErrorsFor(requestId: number): readonly ServerErrorItem[] | null {
        return this.otherAnswerErrors().get(requestId) ?? null;
    }

    protected send(request: ApprovalRequest, body: DecideApprovalRequest): void {
        if (this.isDeciding(request.id)) return;
        this.setOtherAnswerErrors(request.id, null);
        this.setDeciding(request.id, true);
        this.approvalsApi
            .decide(request.id, body)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: () => {
                    this.setDeciding(request.id, false);
                    this.removeRequest(request);
                },
                error: (error: unknown) => {
                    this.setDeciding(request.id, false);
                    this.handleDecideError(request, error);
                },
            });
    }

    private applyLiveUpdate(update: ApprovalLiveUpdate): void {
        if (update.kind === 'approval') {
            const { request_id: requestId, event, status, decided_by_display: decidedBy } = update.event;
            // The approver's own decision is no news; a row they were filling in that closed under them is.
            if (event === 'closed' && this.draftIds.has(requestId) && !this.isDeciding(requestId)) {
                this.draftIds.delete(requestId);
                this.toast.warning(closedElsewhereMessage(status, decidedBy) ?? 'Already decided');
            }
        }
        this.liveReloads.next();
    }

    private reloadFromFirstPage(): void {
        this.currentPage.set(1);
        this.load();
    }

    /**
     * A refused "Other" answer shows under its field. Another approver (or the deadline, or a stop) got there first:
     * say who, and take the row off the Waiting tab. Anything else goes to a toast.
     */
    private handleDecideError(request: ApprovalRequest, error: unknown): void {
        const otherAnswerErrors = extractFieldErrors(error).filter((item) => item.attr === OTHER_ANSWER_FIELD);
        if (otherAnswerErrors.length > 0) {
            this.setOtherAnswerErrors(request.id, otherAnswerErrors);
            return;
        }
        if (extractErrorCode(error) !== ALREADY_DECIDED) {
            this.toast.error(extractServerMessage(error) ?? `Couldn't save the decision. ${httpFailureReason(error)}`);
            return;
        }
        const context = extractErrorContext(error);
        const status = context?.['status'];
        const decidedBy = context?.['decided_by_display'];
        this.toast.warning(
            closedElsewhereMessage(
                typeof status === 'string' ? status : null,
                typeof decidedBy === 'string' ? decidedBy : null
            ) ??
                extractServerMessage(error) ??
                'Already decided'
        );
        this.removeRequest(request);
    }

    /** The request left Waiting for Closed: the counts follow it, as the next read would show them. */
    private removeRequest(request: ApprovalRequest): void {
        this.decidedCount++;
        this.draftIds.delete(request.id);
        this.setOtherAnswerErrors(request.id, null);
        // A live reload may have taken it off already, counts included.
        if (this.requests().some((shown) => shown.id === request.id)) {
            this.requests.update((requests) => requests.filter((shown) => shown.id !== request.id));
            this.totalCount.update((count) => Math.max(0, count - 1));
            this.tabCounts.update(
                (counts) => counts && { pending: Math.max(0, counts.pending - 1), decided: counts.decided + 1 }
            );
            const flowKey = String(request.flow.id);
            this.flowCounts.update((counts) =>
                flowKey in counts ? { ...counts, [flowKey]: Math.max(0, counts[flowKey] - 1) } : counts
            );
        }
        if (this.requests().length > 0 || this.isLoading()) return;
        // The page ran empty: show the page before it, or the requests that moved up into this one.
        if (this.currentPage() > 1) {
            this.currentPage.update((page) => page - 1);
            this.load();
        } else if (this.totalCount() > 0) {
            this.load();
        }
    }

    private setOtherAnswerErrors(requestId: number, errors: readonly ServerErrorItem[] | null): void {
        if (!errors && !this.otherAnswerErrors().has(requestId)) return;
        this.otherAnswerErrors.update((current) => {
            const next = new Map(current);
            if (errors) next.set(requestId, errors);
            else next.delete(requestId);
            return next;
        });
    }

    private setDeciding(requestId: number, deciding: boolean): void {
        this.decidingIds.update((ids) => {
            const next = new Set(ids);
            if (deciding) next.add(requestId);
            else next.delete(requestId);
            return next;
        });
    }
}

/** Groups the requests by flow; the first request seen orders each group, so the groups keep the list's order. */
function groupByFlow(requests: ApprovalRequest[], flowCounts: Record<string, number>): ApprovalFlowGroup[] {
    const flows = new Map<number, ApprovalFlowGroup>();
    for (const request of requests) {
        const { flow } = request;
        let group = flows.get(flow.id);
        if (!group) {
            group = { flowId: flow.id, name: flow.name, count: 0, canOpenFlow: false, requests: [] };
            flows.set(flow.id, group);
        }
        group.requests.push(request);
        // FLOWS:READ on the flow opens its sessions and the flow alike.
        group.canOpenFlow ||= request.can_open_session;
    }
    for (const group of flows.values()) {
        group.count = flowCounts[String(group.flowId)] ?? group.requests.length;
    }
    return [...flows.values()];
}

/** Why a request closed under the approver, or null when only the server can say. */
function closedElsewhereMessage(status: string | null, decidedBy: string | null): string | null {
    if (status === 'timed_out') return 'This request timed out.';
    if (status === 'cancelled') return 'This request was cancelled.';
    return decidedBy ? `Already decided by ${decidedBy}` : null;
}

function toSelectItems(labels: Record<string, string>): SelectItem[] {
    return Object.entries(labels).map(([value, name]) => ({ name, value }));
}

function isResponseTypeFilter(value: unknown): value is ResponseTypeFilter {
    return typeof value === 'string' && Object.hasOwn(RESPONSE_TYPE_FILTERS, value);
}

function isClosedStatusFilter(value: unknown): value is ClosedStatusFilter {
    return typeof value === 'string' && Object.hasOwn(CLOSED_STATUS_FILTERS, value);
}
