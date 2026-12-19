import { DatePipe } from '@angular/common';
import { Component, computed, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { Router } from '@angular/router';
import { AppSvgIconComponent, ButtonComponent, UserAvatarComponent } from '@shared/components';
import { DATE_TIME_FORMAT_24H } from '@shared/constants';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { formatGroupedValue, getRelativeTime } from '@shared/utils';
import { merge } from 'rxjs';

import {
    ApprovalClosedStatus,
    ApprovalDecision,
    ApprovalRequest,
    ApprovalResponseType,
    DecideApprovalRequest,
} from '../../models/approval-request.model';
import { approvalTimeLeft } from '../../utils/approval-time-left.util';
import {
    ApprovalBadgeTone,
    ApprovalStatusBadgeComponent,
} from '../approval-status-badge/approval-status-badge.component';

const TEXT_ANSWER_MAX_LENGTH = 5000;

/** The badge of a closed request: its look and its label. */
interface ApprovalOutcome {
    tone: ApprovalBadgeTone;
    label: string;
}

export const APPROVAL_OUTCOMES: Record<ApprovalClosedStatus, ApprovalOutcome> = {
    approved: { tone: 'approved', label: 'Approved' },
    answered: { tone: 'answered', label: 'Answered' },
    rejected: { tone: 'rejected', label: 'Rejected' },
    timed_out: { tone: 'timed-out', label: 'Timed out' },
    cancelled: { tone: 'stopped', label: 'Stopped' },
};

/** Under the node name: what the approver is asked to give. */
const FORM_LABELS: Record<ApprovalResponseType, string> = {
    boolean: 'Approve / Reject',
    choices: 'Choose one',
    text: 'Text reply',
};

/**
 * One approval request: the question on the left; on the right the form to decide it (pending) or what was decided
 * (closed). It keeps what the approver is writing or choosing, and emits the decision for the page to send.
 */
@Component({
    selector: 'app-approval-request-row',
    imports: [
        DatePipe,
        ReactiveFormsModule,
        MatTooltip,
        TooltipOnOverflowDirective,
        AppSvgIconComponent,
        ButtonComponent,
        UserAvatarComponent,
        ApprovalStatusBadgeComponent,
    ],
    templateUrl: './approval-request-row.component.html',
    styleUrls: ['./approval-request-row.component.scss'],
})
export class ApprovalRequestRowComponent {
    readonly request = input.required<ApprovalRequest>();
    /** The decision is on its way: the buttons wait for the answer. */
    readonly deciding = input(false);
    /** The current time, moved on by the page, for the time left. */
    readonly now = input.required<number>();
    readonly decided = output<DecideApprovalRequest>();
    /** True while the approver has typed or picked something not sent yet. */
    readonly draftChanged = output<boolean>();

    protected readonly chosen = signal<ReadonlySet<string>>(new Set());
    protected readonly isPending = computed(() => this.request().status === 'pending');
    protected readonly formLabel = computed(() => {
        const request = this.request();
        if (request.response_type === 'choices' && request.allow_multiple_choices) return 'Choose one or more';
        return FORM_LABELS[request.response_type];
    });
    /** Waiting only; empty when the request waits forever. */
    protected readonly timeLeft = computed(() => {
        const request = this.request();
        if (request.status !== 'pending' || !request.expires_at) return '';
        return approvalTimeLeft(request.expires_at, this.now());
    });
    protected readonly outcome = computed(() => {
        const status = this.request().status;
        return status === 'pending' ? null : APPROVAL_OUTCOMES[status];
    });
    /** A deadline or a stop gives no answer and names nobody. */
    protected readonly endedWithoutAnswer = computed(() => {
        const status = this.request().status;
        return status === 'timed_out' || status === 'cancelled';
    });
    /** The person who decided, for the outcomes a person gives; null when nobody is named. */
    protected readonly decidedBy = computed(() =>
        this.endedWithoutAnswer() ? null : this.request().decided_by_display || null
    );
    protected readonly decidedAgo = computed(() => getRelativeTime(this.request().decided_at));
    /** The options of an answered Choices request, as chips. */
    protected readonly chosenAnswers = computed(() => {
        const { response_type: responseType, answer } = this.request();
        if (responseType !== 'choices') return [];
        if (Array.isArray(answer)) return answer;
        return typeof answer === 'string' ? [answer] : [];
    });
    /** The answer of a Text request. */
    protected readonly replyText = computed(() => {
        const { response_type: responseType, answer } = this.request();
        return responseType === 'text' && typeof answer === 'string' ? answer : '';
    });

    protected readonly comment = new FormControl('', { nonNullable: true });
    protected readonly answerText = new FormControl('', { nonNullable: true });
    protected readonly DATE_TIME_FORMAT_24H = DATE_TIME_FORMAT_24H;
    protected readonly TEXT_ANSWER_MAX_LENGTH = TEXT_ANSWER_MAX_LENGTH;
    protected readonly maxLengthLabel = formatGroupedValue(TEXT_ANSWER_MAX_LENGTH);

    private readonly router = inject(Router);
    private hasDraft = false;

    constructor() {
        merge(this.comment.valueChanges, this.answerText.valueChanges)
            .pipe(takeUntilDestroyed())
            .subscribe(() => this.reportDraft());
    }

    protected openSession(): void {
        const { flow, session_id: sessionId } = this.request();
        void this.router.navigate(['/graph', flow.id, 'session', sessionId]);
    }

    protected decide(decision: ApprovalDecision): void {
        if (this.deciding()) return;
        const comment = this.comment.value.trim();
        this.decided.emit(comment ? { decision, comment } : { decision });
    }

    /** One answer: the option replaces the choice. Several: the option goes in or out. */
    protected pickChoice(option: string): void {
        if (!this.request().allow_multiple_choices) {
            this.chosen.set(new Set([option]));
        } else {
            this.chosen.update((chosen) => {
                const next = new Set(chosen);
                if (next.has(option)) next.delete(option);
                else next.add(option);
                return next;
            });
        }
        this.reportDraft();
    }

    protected isChosen(option: string): boolean {
        return this.chosen().has(option);
    }

    /** The length the limit checks: the answer as it is sent. */
    protected answerLength(): number {
        return this.trimmedAnswerText().length;
    }

    protected answerLengthLabel(): string {
        return formatGroupedValue(this.answerLength());
    }

    protected hasAnswer(): boolean {
        return this.answer() !== null;
    }

    /** Why Submit answer is disabled, or nothing once it is not. */
    protected submitHint(): string {
        if (this.hasAnswer()) return '';
        if (this.request().response_type !== 'text') return 'Choose an answer first';
        return this.answerLength() > TEXT_ANSWER_MAX_LENGTH
            ? `The answer can have at most ${this.maxLengthLabel} characters`
            : 'Write an answer first';
    }

    protected submitAnswer(): void {
        const answer = this.answer();
        if (answer === null || this.deciding()) return;
        this.decided.emit({ answer });
    }

    /** The answer of a Choices or Text request as it is sent, or null while there is none (or it is too long). */
    private answer(): string | string[] | null {
        const request = this.request();
        switch (request.response_type) {
            case 'text': {
                // Trimmed, so the first line also loses its leading indentation.
                const text = this.trimmedAnswerText();
                if (text.length > TEXT_ANSWER_MAX_LENGTH) return null;
                return text || null;
            }
            case 'choices': {
                // In the author's order, whatever order the approver clicked.
                const chosen = request.choices.filter((option) => this.chosen().has(option));
                if (chosen.length === 0) return null;
                return request.allow_multiple_choices ? chosen : chosen[0];
            }
            case 'boolean':
                return null;
        }
    }

    private reportDraft(): void {
        const hasDraft = !!this.comment.value.trim() || !!this.trimmedAnswerText() || this.chosen().size > 0;
        if (hasDraft === this.hasDraft) return;
        this.hasDraft = hasDraft;
        this.draftChanged.emit(hasDraft);
    }

    private trimmedAnswerText(): string {
        return this.answerText.value.trim();
    }
}
