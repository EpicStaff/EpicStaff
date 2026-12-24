import { Component, computed, input } from '@angular/core';
import { AppSvgIconComponent } from '@shared/components';

/** The look of a badge: one per closed status, and `waiting` for the time left on a waiting request. */
export type ApprovalBadgeTone = 'waiting' | 'approved' | 'answered' | 'rejected' | 'timed-out' | 'stopped';

/** The sprite icon of each tone, and its size in the 20px icon box; `stopped` draws a filled square instead. */
const BADGE_ICONS: Record<Exclude<ApprovalBadgeTone, 'stopped'>, { icon: string; size: string }> = {
    // The clock sprite fills its whole box; the others leave a margin, so it is drawn smaller to match them.
    waiting: { icon: 'clock', size: '14px' },
    approved: { icon: 'check', size: '20px' },
    answered: { icon: 'check', size: '20px' },
    rejected: { icon: 'x', size: '20px' },
    'timed-out': { icon: 'history', size: '18px' },
};

/** The status of an approval request: an icon and a short label on a tint of the same colour. */
@Component({
    selector: 'app-approval-status-badge',
    imports: [AppSvgIconComponent],
    templateUrl: './approval-status-badge.component.html',
    styleUrls: ['./approval-status-badge.component.scss'],
})
export class ApprovalStatusBadgeComponent {
    readonly tone = input.required<ApprovalBadgeTone>();
    readonly label = input.required<string>();

    protected readonly icon = computed(() => {
        const tone = this.tone();
        return tone === 'stopped' ? null : BADGE_ICONS[tone];
    });
}
