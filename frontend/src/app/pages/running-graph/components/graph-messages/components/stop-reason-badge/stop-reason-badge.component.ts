import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { FinishStopReason } from '../../../../models/graph-session-message.model';

type StopReasonTone = 'success' | 'warning' | 'error';

const STOP_REASONS: Record<FinishStopReason, { label: string; tone: StopReasonTone }> = {
    completed: { label: 'Completed', tone: 'success' },
    schema_satisfied: { label: 'Output matches schema', tone: 'success' },
    max_iter_reached: { label: 'Max iterations reached', tone: 'warning' },
    max_tool_calls_reached: { label: 'Max tool calls reached', tone: 'warning' },
    max_consecutive_failures: { label: 'Too many tool errors in a row', tone: 'warning' },
    spend_limit_reached: { label: 'Spend limit reached', tone: 'warning' },
    token_budget_reached: { label: 'Token budget reached', tone: 'warning' },
    timeout: { label: 'Timed out', tone: 'error' },
    llm_error: { label: 'LLM error', tone: 'error' },
};

@Component({
    selector: 'app-stop-reason-badge',
    changeDetection: ChangeDetectionStrategy.OnPush,
    host: { '[attr.data-tone]': 'view().tone' },
    template: `{{ view().label }}`,
    styles: `
        :host {
            display: inline-flex;
            padding: 0.15rem 0.6rem;
            border-radius: 999px;
            font-size: var(--text-body-small-large-size);
            font-weight: var(--text-body-small-large-weight);
            white-space: nowrap;
            flex-shrink: 0;
        }

        :host([data-tone='success']) {
            color: #30a46c;
            background-color: rgba(48, 164, 108, 0.15);
        }

        :host([data-tone='warning']) {
            color: #fbbf24;
            background-color: rgba(251, 191, 36, 0.15);
        }

        :host([data-tone='error']) {
            color: var(--color-error);
            background-color: var(--color-error-background);
        }
    `,
})
export class StopReasonBadgeComponent {
    readonly stopReason = input.required<string>();

    readonly view = computed(
        () =>
            STOP_REASONS[this.stopReason() as FinishStopReason] ?? {
                label: this.stopReason(),
                tone: 'warning' as StopReasonTone,
            }
    );
}
