import { Component, computed, input } from '@angular/core';
import { StatusBadgeComponent, StatusBadgeTone } from '@shared/components';

/** The look of a badge: one per closed status, and `waiting` for the time left on a waiting request. */
export type ApprovalBadgeTone = 'waiting' | 'approved' | 'answered' | 'rejected' | 'timed-out' | 'stopped';

interface ApprovalBadgeView {
    tone: StatusBadgeTone;
    /** Null for a stopped request: its badge draws a stop square instead. */
    icon: string | null;
}

const APPROVAL_BADGE_VIEWS: Readonly<Record<ApprovalBadgeTone, ApprovalBadgeView>> = {
    waiting: { tone: 'orange', icon: 'clock' },
    approved: { tone: 'success', icon: 'check' },
    answered: { tone: 'accent', icon: 'check' },
    rejected: { tone: 'error', icon: 'x' },
    'timed-out': { tone: 'neutral', icon: 'history' },
    stopped: { tone: 'error', icon: null },
};

/** The status of an approval request as the shared status chip. */
@Component({
    selector: 'app-approval-status-badge',
    imports: [StatusBadgeComponent],
    templateUrl: './approval-status-badge.component.html',
    styleUrls: ['./approval-status-badge.component.scss'],
})
export class ApprovalStatusBadgeComponent {
    readonly tone = input.required<ApprovalBadgeTone>();
    readonly label = input.required<string>();

    protected readonly view = computed(() => APPROVAL_BADGE_VIEWS[this.tone()]);
}
