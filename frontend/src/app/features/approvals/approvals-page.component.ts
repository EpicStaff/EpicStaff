import { DatePipe } from '@angular/common';
import { Component, DestroyRef, inject, OnInit, signal, WritableSignal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import {
    ButtonComponent,
    CheckboxComponent,
    FetchErrorStateComponent,
    PaginationControlsComponent,
    TabButtonComponent,
    TextareaComponent,
} from '@shared/components';
import { DATE_TIME_FORMAT_24H } from '@shared/constants';
import { extractErrorCode, extractErrorContext, extractServerMessage, httpFailureReason } from '@shared/utils';
import { Subscription } from 'rxjs';

import { ToastService } from '../../services/notifications';
import {
    ALREADY_DECIDED,
    ApprovalAnswer,
    ApprovalDecision,
    ApprovalListStatus,
    ApprovalRequest,
    DecideApprovalRequest,
} from './models/approval-request.model';
import { ApprovalsApiService } from './services/approvals-api.service';

const PAGE_SIZE = 20;
const TEXT_ANSWER_MAX_LENGTH = 5000;

/** A request on the page, with what its approver is writing or choosing (used on the Open tab only). */
interface ApprovalRow {
    request: ApprovalRequest;
    comment: FormControl<string>;
    answerText: FormControl<string>;
    chosen: WritableSignal<ReadonlySet<string>>;
    outcome: string;
    shownAnswer: string;
}

interface ApprovalTab {
    status: ApprovalListStatus;
    label: string;
}

/** The approval requests the user is a listed approver of: decide the open ones, look back at the decided ones. */
@Component({
    selector: 'app-approvals-page',
    imports: [
        DatePipe,
        ReactiveFormsModule,
        RouterLink,
        ButtonComponent,
        CheckboxComponent,
        FetchErrorStateComponent,
        PaginationControlsComponent,
        TabButtonComponent,
        TextareaComponent,
    ],
    templateUrl: './approvals-page.component.html',
    styleUrls: ['./approvals-page.component.scss'],
})
export class ApprovalsPageComponent implements OnInit {
    protected readonly activeTab = signal<ApprovalListStatus>('pending');
    protected readonly rows = signal<ApprovalRow[]>([]);
    protected readonly totalCount = signal(0);
    protected readonly currentPage = signal(1);
    protected readonly isLoading = signal(false);
    protected readonly loadFailed = signal(false);
    /** Requests whose decision is on its way; their buttons wait for the answer. */
    protected readonly decidingIds = signal<ReadonlySet<number>>(new Set());

    protected readonly tabs: ApprovalTab[] = [
        { status: 'pending', label: 'Open' },
        { status: 'decided', label: 'Decided' },
    ];
    protected readonly pageSize = PAGE_SIZE;
    protected readonly DATE_TIME_FORMAT_24H = DATE_TIME_FORMAT_24H;

    private readonly approvalsApi = inject(ApprovalsApiService);
    private readonly toast = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);
    private loadSubscription: Subscription | null = null;

    ngOnInit(): void {
        this.load();
    }

    protected selectTab(status: ApprovalListStatus): void {
        if (status === this.activeTab()) return;
        this.activeTab.set(status);
        this.currentPage.set(1);
        this.load();
    }

    protected changePage(page: number): void {
        this.currentPage.set(page);
        this.load();
    }

    protected load(): void {
        const status = this.activeTab();
        const offset = (this.currentPage() - 1) * PAGE_SIZE;
        this.loadSubscription?.unsubscribe();
        this.isLoading.set(true);
        this.loadFailed.set(false);
        this.loadSubscription = this.approvalsApi
            .getRequests(status, PAGE_SIZE, offset)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (page) => {
                    this.rows.set(page.results.map(toRow));
                    this.totalCount.set(page.count);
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

    protected decide(row: ApprovalRow, decision: ApprovalDecision): void {
        const comment = row.comment.value.trim();
        this.send(row.request.id, comment ? { decision, comment } : { decision });
    }

    protected chooseOne(row: ApprovalRow, option: string): void {
        row.chosen.set(new Set([option]));
    }

    protected toggleChoice(row: ApprovalRow, option: string, checked: boolean): void {
        row.chosen.update((chosen) => {
            const next = new Set(chosen);
            if (checked) next.add(option);
            else next.delete(option);
            return next;
        });
    }

    protected isChosen(row: ApprovalRow, option: string): boolean {
        return row.chosen().has(option);
    }

    protected hasAnswer(row: ApprovalRow): boolean {
        return answerOf(row) !== null;
    }

    /** Why Submit is disabled, or nothing once it is not. */
    protected submitHint(row: ApprovalRow): string {
        if (this.hasAnswer(row)) return '';
        if (row.request.response_type !== 'text') return 'Choose an answer first';
        return trimmedAnswerText(row).length > TEXT_ANSWER_MAX_LENGTH
            ? `The answer can have at most ${TEXT_ANSWER_MAX_LENGTH} characters`
            : 'Write an answer first';
    }

    protected submitAnswer(row: ApprovalRow): void {
        const answer = answerOf(row);
        if (answer === null) return;
        this.send(row.request.id, { answer });
    }

    private send(requestId: number, body: DecideApprovalRequest): void {
        if (this.isDeciding(requestId)) return;
        this.setDeciding(requestId, true);
        this.approvalsApi
            .decide(requestId, body)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: () => {
                    this.setDeciding(requestId, false);
                    this.removeRow(requestId);
                },
                error: (error: unknown) => {
                    this.setDeciding(requestId, false);
                    this.handleDecideError(requestId, error);
                },
            });
    }

    /** Another approver (or the deadline, or a stop) got there first: say who, and take the row off the Open tab. */
    private handleDecideError(requestId: number, error: unknown): void {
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
        this.removeRow(requestId);
    }

    private removeRow(requestId: number): void {
        this.rows.update((rows) => rows.filter((row) => row.request.id !== requestId));
        this.totalCount.update((count) => Math.max(0, count - 1));
        if (this.rows().length > 0) return;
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

function toRow(request: ApprovalRequest): ApprovalRow {
    return {
        request,
        comment: new FormControl('', { nonNullable: true }),
        answerText: new FormControl('', { nonNullable: true }),
        chosen: signal<ReadonlySet<string>>(new Set()),
        outcome: outcomeLabel(request),
        shownAnswer: request.status === 'answered' ? answerLabel(request.answer) : '',
    };
}

/** The answer of a Choices or Text row as it is sent, or null while there is none (or it is too long). */
function answerOf(row: ApprovalRow): string | string[] | null {
    switch (row.request.response_type) {
        case 'text': {
            // Trimmed, so the first line also loses its leading indentation.
            const text = trimmedAnswerText(row);
            if (text.length > TEXT_ANSWER_MAX_LENGTH) return null;
            return text || null;
        }
        case 'choices': {
            // In the author's order, whatever order the approver clicked.
            const chosen = row.request.choices.filter((option) => row.chosen().has(option));
            if (chosen.length === 0) return null;
            return row.request.allow_multiple_choices ? chosen : chosen[0];
        }
        case 'boolean':
            return null;
    }
}

function answerLabel(answer: ApprovalAnswer | null): string {
    if (Array.isArray(answer)) return answer.join(', ');
    return typeof answer === 'string' ? answer : '';
}

/** How a request that left the Open tab ended. */
function outcomeLabel(request: ApprovalRequest): string {
    const decidedBy = request.decided_by_display ?? '';
    switch (request.status) {
        case 'approved':
            return `Approved by ${decidedBy}`;
        case 'rejected':
            return `Rejected by ${decidedBy}`;
        case 'answered':
            return `Answered by ${decidedBy}`;
        case 'timed_out':
            return 'Timed out';
        case 'cancelled':
            return 'Cancelled';
        case 'pending':
            return '';
    }
}

/** The Text answer as it would be sent, before the length check. */
function trimmedAnswerText(row: ApprovalRow): string {
    return row.answerText.value.trim();
}
