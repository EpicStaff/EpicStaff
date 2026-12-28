import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { StatusBadgeComponent, StatusBadgeTone } from '@shared/components';

import { FinishStopReason } from '../../../../models/graph-session-message.model';

interface StopReasonView {
    label: string;
    tone: StatusBadgeTone;
}

const STOP_REASONS: Record<FinishStopReason, StopReasonView> = {
    completed: { label: 'Completed', tone: 'success' },
    schema_satisfied: { label: 'Output matches schema', tone: 'accent' },
    max_iter_reached: { label: 'Max iterations reached', tone: 'warning' },
    max_tool_calls_reached: { label: 'Max tool calls reached', tone: 'warning' },
    max_consecutive_failures: { label: 'Too many tool errors in a row', tone: 'warning' },
    spend_limit_reached: { label: 'Spend limit reached', tone: 'warning' },
    token_budget_reached: { label: 'Token budget reached', tone: 'warning' },
    timeout: { label: 'Timed out', tone: 'error' },
    llm_error: { label: 'LLM error', tone: 'error' },
};

/** Why an agent stopped, as a status chip; a reason this list does not know shows as it came, as a warning. */
@Component({
    selector: 'app-stop-reason-badge',
    imports: [StatusBadgeComponent],
    changeDetection: ChangeDetectionStrategy.OnPush,
    template: `<app-status-badge
        [label]="view().label"
        [tone]="view().tone"
    />`,
    styles: `
        :host {
            display: inline-flex;
            flex-shrink: 0;
        }
    `,
})
export class StopReasonBadgeComponent {
    readonly stopReason = input.required<string>();

    protected readonly view = computed<StopReasonView>(
        () =>
            STOP_REASONS[this.stopReason() as FinishStopReason] ?? {
                label: this.stopReason(),
                tone: 'warning',
            }
    );
}
