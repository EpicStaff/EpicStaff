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
import {
    extractErrorCode,
    extractErrorContext,
    extractServerMessage,
    flowUrl,
    httpFailureReason,
    tickingNow,
} from '@shared/utils';
import { debounce, debounceTime, map, of, Subject, Subscription, timer } from 'rxjs';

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
    ApprovalRequest,
    ApprovalResponseType,
    DecideApprovalRequest,
} from './models/approval-request.model';
import { ApprovalsApiService } from './services/approvals-api.service';

const DEFAULT_PAGE_SIZE = 20;
const MIN_PAGE_SIZE = 10;
const MAX_PAGE_SIZE = 200;
const PAGE_SIZE_STEP = 10;
const SEARCH_DEBOUNCE_MS = 300;
/** Typing a size into the stepper emits every keystroke: read once the number settles. */
const PAGE_SIZE_DEBOUNCE_MS = 300;
/** The time left shows whole minutes, so it moves on once a minute. */
const TIME_LEFT_TICK_MS = 60_000;
/** The toolbar filters' value for "no filter". */
const ALL = 'all';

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

/** The approval requests the user is a listed approver of: decide the pending ones, look back at the closed ones. */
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
        { status: 'pending', label: 'Pending' },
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
    private readonly typedSearches = new Subject<string>();
    private readonly typedPageSizes = new Subject<number>();
    private loadSubscription: Subscription | null = null;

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

    protected load(): void {
        const status = this.activeTab();
        const pageSize = this.pageSize();
        const responseType = this.responseType();
        const closedStatus = this.closedStatus();
        this.loadSubscription?.unsubscribe();
        this.isLoading.set(true);
        this.loadFailed.set(false);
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
                    this.requests.set(page.results);
                    this.totalCount.set(page.count);
                    this.tabCounts.set(page.tab_counts);
                    this.flowCounts.set(page.flow_counts);
                    this.isLoading.set(false);
                },
                error: () => {
                    this.loadFailed.set(true);
                    this.isLoading.set(false);
                },
            });
    }

    protected isDeciding(requestId: number): boolean {
        return this.decidingIds().has(requestId);
    }

    protected send(request: ApprovalRequest, body: DecideApprovalRequest): void {
        if (this.isDeciding(request.id)) return;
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

    private reloadFromFirstPage(): void {
        this.currentPage.set(1);
        this.load();
    }

    /** Another approver (or the deadline, or a stop) got there first: say who, and take the row off the Pending tab. */
    private handleDecideError(request: ApprovalRequest, error: unknown): void {
        if (extractErrorCode(error) !== ALREADY_DECIDED) {
            this.toast.error(extractServerMessage(error) ?? `Couldn't save the decision. ${httpFailureReason(error)}`);
            return;
        }
        const context = extractErrorContext(error);
        if (context?.['status'] === 'timed_out') {
            this.toast.warning('This request timed out.');
        } else {
            const decidedBy = context?.['decided_by_display'];
            this.toast.warning(
                typeof decidedBy === 'string' && decidedBy
                    ? `Already decided by ${decidedBy}`
                    : (extractServerMessage(error) ?? 'Already decided')
            );
        }
        this.removeRequest(request);
    }

    /** The request left Pending for Closed: the counts follow it, as the next read would show them. */
    private removeRequest(request: ApprovalRequest): void {
        this.requests.update((requests) => requests.filter((shown) => shown.id !== request.id));
        this.totalCount.update((count) => Math.max(0, count - 1));
        this.tabCounts.update(
            (counts) => counts && { pending: Math.max(0, counts.pending - 1), decided: counts.decided + 1 }
        );
        const flowKey = String(request.flow.id);
        this.flowCounts.update((counts) =>
            flowKey in counts ? { ...counts, [flowKey]: Math.max(0, counts[flowKey] - 1) } : counts
        );
        if (this.requests().length > 0) return;
        // The page ran empty: show the page before it, or the requests that moved up into this one.
        if (this.currentPage() > 1) {
            this.currentPage.update((page) => page - 1);
            this.load();
        } else if (this.totalCount() > 0) {
            this.load();
        }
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

function toSelectItems(labels: Record<string, string>): SelectItem[] {
    return Object.entries(labels).map(([value, name]) => ({ name, value }));
}

function isResponseTypeFilter(value: unknown): value is ResponseTypeFilter {
    return typeof value === 'string' && Object.hasOwn(RESPONSE_TYPE_FILTERS, value);
}

function isClosedStatusFilter(value: unknown): value is ClosedStatusFilter {
    return typeof value === 'string' && Object.hasOwn(CLOSED_STATUS_FILTERS, value);
}
